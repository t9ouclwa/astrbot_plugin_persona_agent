import { createClient } from './reference/lib/bili.js';
import { createQrLogin } from './local-qr.mjs';
import { mkdir, open, rename, rm } from 'node:fs/promises';
import { join } from 'node:path';
import { randomUUID } from 'node:crypto';

const bvidPattern = /^BV[a-zA-Z0-9]{10}$/;
const apiHosts = new Set(['api.bilibili.com', 'passport.bilibili.com']);
const subtitleHosts = new Set(['aisubtitle.hdslb.com', 'subtitle.hdslb.com']);
const text = (value, limit) => String(value ?? '').trim().slice(0, limit);

function readonlyTransport(fetchImpl) {
  return (input, options = {}) => {
    const url = new URL(input);
    if (url.protocol !== 'https:' || url.port || url.username || url.password ||
        (options.method ?? 'GET').toUpperCase() !== 'GET' ||
        (!apiHosts.has(url.hostname) && !subtitleHosts.has(url.hostname))) {
      throw new Error('Bilibili request outside permitted read endpoints');
    }
    const headers = new Headers(options.headers);
    if (!apiHosts.has(url.hostname)) headers.delete('cookie');
    return fetchImpl(url, { ...options, headers, redirect: 'error' });
  };
}

function exposure(video, sourcePool) {
  return {
    bvid: video.bvid,
    canonical_url: 'https://www.bilibili.com/video/' + video.bvid,
    title: text(video.title, 200),
    creator: text(video.up, 100),
    category: text(video.tname, 80),
    source_pool: sourcePool,
    reading_state: 'metadata_only',
  };
}

export function createReader({ cookie, fetchImpl = globalThis.fetch, now } = {}) {
  const client = createClient({ cookie, fetchImpl: readonlyTransport(fetchImpl), now });

  async function discover(sourcePool, { bvid, limit = 20, page = 1, query = '' } = {}) {
    if (!Number.isInteger(limit) || limit < 1 || limit > 20) throw new RangeError('Invalid discovery limit');
    let response;
    switch (sourcePool) {
      case 'homepage': response = await client.homepage(limit, page); break;
      case 'popular': response = await client.popular(limit, page); break;
      case 'search':
        if (typeof query !== 'string' || query.length < 2 || query.length > 40 || /[\r\n]/.test(query)) throw new TypeError('Invalid public topic');
        response = await client.search(query, { page, pageSize: limit });
        break;
      case 'ranking': response = await client.ranking(); break;
      case 'related':
        if (!bvidPattern.test(bvid)) throw new TypeError('Invalid BVID');
        response = await client.related(bvid, limit);
        break;
      default: throw new TypeError('Unsupported discovery source');
    }
    if (!response.ok) return { ok: false, reason: response.code === 'NOT_LOGIN' ? 'login_required' : 'feed_unavailable' };
    const unique = new Map();
    const start = sourcePool === 'ranking' ? (page - 1) * limit : 0;
    for (const video of response.data.slice(start)) {
      if (bvidPattern.test(video.bvid) && !unique.has(video.bvid)) {
        unique.set(video.bvid, exposure(video, sourcePool));
      }
      if (unique.size >= limit) break;
    }
    return { ok: true, videos: [...unique.values()] };
  }

  async function read(bvid) {
    if (!bvidPattern.test(bvid)) throw new TypeError('Invalid BVID');
    const detail = await client.view(bvid);
    if (!detail.ok || detail.data.bvid !== bvid) return { ok: false, reason: 'video_unavailable' };
    const video = { ...exposure(detail.data, 'video_detail'), description: text(detail.data.desc, 1200), duration: Number(detail.data.duration)||0 };
    const track = detail.data.cid ? await client.subtitle(bvid, detail.data.cid) : null;
    const all=track?.ok?track.data.filter(line=>Number.isFinite(line.t)&&line.t>=0&&typeof line.text==='string'&&line.text):[];
    let bytes=0;
    const full_passages=[];
    for(const line of all.slice(0,10000)){
      bytes+=Buffer.byteLength(line.text,'utf8');
      if(bytes>2*1024*1024)break;
      full_passages.push({start_seconds:line.t,text:line.text});
    }
    const natural=full_passages.filter(line=>!/^ENC:[A-Z0-9_]+[\[【]|^【密文\s*\d+\//.test(line.text.trim()));
    const selected=natural.length<=24?natural:Array.from({length:24},(_,i)=>natural[Math.round(i*(natural.length-1)/23)]);
    const passages=selected.map(line=>({...line,text:text(line.text,150)}));
    return {
      ok: true,
      video: { ...video, reading_state: passages.length ? 'subtitle_excerpt' : 'metadata_only' },
      passages,
      full_passages,
      full_description:text(detail.data.desc,16384),
      source_complete:full_passages.length===all.length,
      truncated:Boolean(full_passages.length>passages.length||selected.some(line=>line.text.length>150)),
    };
  }

  return Object.freeze({ discover, read });
}

export function createLocalLogin({ stateDir, fetchImpl = globalThis.fetch, now }) {
  if (typeof stateDir !== "string" || !stateDir.startsWith("/")) throw new TypeError("An isolated absolute state directory is required");
  const login = createQrLogin({ fetchImpl: readonlyTransport(fetchImpl), now });
  return Object.freeze({
    async start() {
      const result = await login.start();
      return result.ok ? result : { ok: false, reason: 'qr_unavailable' };
    },
    async poll(key) {
      const { state, account } = await login.poll(key);
      return { state, account: account ?? null };
    },
    async confirm(key) {
      const { state, account } = await login.poll(key);
      if (state !== 'confirmed' || !/^[1-9][0-9]*$/.test(account?.mid ?? '')) {
        return { ok: false, reason: 'account_unverified' };
      }
      const result = await login.save(key, async ({ cookie, account }) => {
        const readCookie = cookie.split(';').map(part => part.trim())
          .filter(part => /^(SESSDATA|buvid3|DedeUserID|DedeUserID__ckMd5)=/.test(part))
          .join('; ');
        await mkdir(stateDir, { recursive: true, mode: 0o700 });
        const temporary = join(stateDir, 'pending-' + randomUUID());
        const file = await open(temporary, 'wx', 0o600);
        try {
          try {
            await file.writeFile(JSON.stringify({ cookie: readCookie, account, csrf: cookie.match(/(?:^|;\s*)bili_jct=([a-f0-9]{32})(?:;|$)/i)?.[1] }));
          } finally {
            await file.close();
          }
          await rename(temporary, join(stateDir, 'owner.json'));
        } finally {
          await rm(temporary, { force: true });
        }
      });
      return result.ok ? { ok: true, account } : { ok: false, reason: 'save_failed' };
    },
    cancel: login.drop,
  });
}
