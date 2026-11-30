"""Bounded local media cache and timestamped full-frame/detail extraction."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio, json, math, os, re, shutil, subprocess, tempfile, time
from io import BytesIO
from pathlib import Path
BVID = re.compile('BV[A-Za-z0-9]{10}\\Z')
TTL = 86400
CACHE_LIMIT = 512 * 1024 * 1024

def probe(path):
    from .media_tools import probe_file
    return probe_file(path)

def cache_path(data, bvid):
    if not BVID.fullmatch(bvid):
        raise ValueError('invalid_bvid')
    folder = Path(data) / 'bilibili-media'
    folder.mkdir(mode=448, parents=True, exist_ok=True)
    path = folder / (bvid + '.mp4')
    if path.is_symlink() or path.resolve().parent != folder.resolve():
        raise ValueError('unsafe_cache_path')
    return path

def cached(data, bvid):
    path = cache_path(data, bvid)
    if not path.is_file() or time.time() - path.stat().st_mtime > TTL:
        return None
    try:
        return (path, probe(path))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

def keep(data, bvid, media):
    info = probe(media)
    path = cache_path(data, bvid)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.media-')
    os.close(fd)
    try:
        shutil.copyfile(media, temporary)
        os.chmod(temporary, 384)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    files = sorted((p for p in path.parent.glob('BV*.mp4') if not p.is_symlink() and BVID.fullmatch(p.stem)), key=lambda p: p.stat().st_mtime)
    size = sum((p.stat().st_size for p in files))
    for old in files:
        if old == path:
            continue
        if size <= CACHE_LIMIT and time.time() - old.stat().st_mtime <= TTL:
            continue
        size -= old.stat().st_size
        old.unlink()
    return (path, info)

def details(media, requests):
    from PIL import Image
    from .media_tools import ffmpeg_exe
    result = []
    for request in requests[:3]:
        at = float(request['at'])
        raw = subprocess.check_output([ffmpeg_exe(), '-nostdin', '-v', 'error', '-protocol_whitelist', 'file', '-threads', '2', '-ss', str(at), '-i', str(media), '-map', '0:v:0', '-frames:v', '1', '-vf', 'scale=min(1280\\,iw):-2', '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1'], timeout=15, stderr=subprocess.DEVNULL)
        images = [raw]
        if request.get('kind') == 'text':
            with Image.open(BytesIO(raw)) as frame:
                crop = frame.crop((0, int(frame.height * 0.7), frame.width, frame.height))
                crop.thumbnail((1600, 640))
                output = BytesIO()
                crop.save(output, format='JPEG', quality=90)
                images.append(output.getvalue())
        result.append({**request, 'images': images, 'width_limit': 1280})
    return result

async def local_asr(data, audio):
    import sys
    from .media_tools import ffmpeg_exe
    model=Path(os.environ.get('AGENT_ASR_MODEL',''))
    tokens=Path(os.environ.get('AGENT_ASR_TOKENS',''))
    if not enabled('voice') or not model.is_file() or not tokens.is_file():
        return {'ok': False, 'reason': 'local_asr_not_configured'}
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / 'audio.wav'
        convert = await asyncio.create_subprocess_exec('ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file', '-threads', '2', '-i', str(audio), '-t', '1800', '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(wav), stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        try:
            if await asyncio.wait_for(convert.wait(), 45):
                return {'ok': False, 'reason': 'audio_decode_failed'}
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if convert.returncode is None:
                convert.kill()
                await convert.wait()
            raise
        proc = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).with_name('local_video_asr.py')), str(wav), str(model), str(tokens), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            raw, _ = await asyncio.wait_for(proc.communicate(), 180)
            return json.loads(raw) if len(raw) <= 2 * 1024 * 1024 else {'ok': False, 'reason': 'transcript_limit'}
        except (asyncio.TimeoutError, asyncio.CancelledError):
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise


def save_montages(data,bvid,images):
    if not BVID.fullmatch(bvid):raise ValueError('invalid_bvid')
    root=Path(data)/'bilibili-montages';folder=root/bvid
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    if folder.is_symlink() or folder.resolve().parent!=root.resolve():raise ValueError('unsafe_cache_path')
    for index,raw in enumerate(images[:20]):
        if not raw.startswith(b'\xff\xd8') or len(raw)>3*1024*1024:raise ValueError('invalid_montage')
        fd,temp=tempfile.mkstemp(dir=folder,prefix='.montage-')
        try:
            with os.fdopen(fd,'wb') as out:out.write(raw)
            os.replace(temp,folder/(str(index)+'.jpg'))
        finally:Path(temp).unlink(missing_ok=True)
    for old in folder.glob('*.jpg'):
        if old.stem.isdigit() and int(old.stem)>=len(images):old.unlink()
    # Cache lifetime and byte bound are independent of source/experience records.
    files=sorted((f for f in root.glob('BV*/*.jpg') if f.is_file() and not f.is_symlink()),key=lambda f:f.stat().st_mtime)
    size=sum(f.stat().st_size for f in files)
    for old in files:
        if old.parent==folder:continue
        n=old.stat().st_size
        if size>128*1024*1024 or time.time()-old.stat().st_mtime>7*86400:old.unlink();size-=n
