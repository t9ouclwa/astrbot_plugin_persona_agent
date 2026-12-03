import test from 'node:test';
import assert from 'node:assert/strict';
import {categories,growthTopics,imageTopics,researchTopics,videoGroups} from '../agent_workbench/static/record-view.mjs';

test('empty growth and images have no invented persona, interests or default open panels',()=>{
 const html=growthTopics({topics:[]})+imageTopics({images:[],saved_images:0});
 assert.match(html,/还没有/);assert.doesNotMatch(html,/<img|\sopen(?:[\s=>])/);
});
test('untrusted titles, aliases, reflections and links remain escaped and inert',()=>{
 const html=growthTopics({topics:[{key:'"><script>',topic:'<img onerror=alert(1)>',aliases:['safe','<script>'],category:'<svg>',count:1,records:[{content:'<script>bad()</script>',url:'javascript:alert(1)',updated:1}]}]});
 assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script|<img|href="javascript:/);
});
test('research keeps repeated runs beneath one topic in supplied chronological order',()=>{
 const html=researchTopics({items:[{id:2,query:'后续合成查询',started:200,state:'complete'},{id:1,query:'最初合成查询',started:100,state:'complete'}],topics:[{key:'fixture',topic:'合成主题',category:'音乐',count:2,run_ids:[1,2]}]});
 assert.equal((html.match(/data-topic=/g)||[]).length,1);assert.ok(html.indexOf('最初合成查询')<html.indexOf('后续合成查询'));assert.doesNotMatch(html,/\sopen(?:[\s=>])/);
});
test('gallery uses the authenticated local cache and lazy bridge attributes',()=>{
 const data={saved_images:1,images:[{key:'fixture',topic:'合成主题',category:'其他主题',count:1,records:[{id:1,caption:'合成图片',reason:'合成理由',page_url:'https://example.invalid/source',image_url:'https://example.invalid/external'}]}]};
 const native=imageTopics(data,{bridge:true}),standalone=imageTopics(data);
 assert.match(native,/data-gallery="\/api\/core\/gallery\?id=1"/);assert.match(standalone,/src="\/api\/core\/gallery\?id=1"/);
 assert.doesNotMatch(native,/src="https:/);assert.doesNotMatch(standalone,/src="https:/);assert.match(native,/loading="lazy"/);
});
test('uninterested videos only expose a title and cost index and do not mutate source records',()=>{
 const rows=[{bvid:'a',title:'合成标题',reflection:'应留在完整依据中的感想'}],before=structuredClone(rows);
 const html=videoGroups({categories:[],other_bvids:[],archived:[{bvid:'a',title:'合成标题',cost:20}],archived_count:1},rows,()=>{throw Error('archived body must not render')});
 assert.match(html,/合成标题/);assert.match(html,/0\.0000/);assert.doesNotMatch(html,/应留在完整依据中的感想/);assert.deepEqual(rows,before);
 const groups=[{category:'其他主题',topic:'b'},{category:'音乐',topic:'a'}];const copy=structuredClone(groups);
 const sorted=categories(groups,g=>g.topic);assert.ok(sorted.indexOf('音乐')<sorted.indexOf('其他主题'));assert.deepEqual(groups,copy);
});
