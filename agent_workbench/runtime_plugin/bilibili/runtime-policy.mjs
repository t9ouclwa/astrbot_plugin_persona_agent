/** Read the canonical configuration again at dispatch, never a copied native preset. */
import {DatabaseSync} from 'node:sqlite';
import {join,resolve} from 'node:path';
export function policy(directory,environment=process.env) {
  const root=environment.AGENT_WORKBENCH_DATA||join(directory,'..','workbench');
  const db=new DatabaseSync(join(resolve(root),'workbench.sqlite3'),{readOnly:true});
  try { const row=db.prepare('SELECT payload FROM config WHERE id=1').get();return JSON.parse(row.payload); }
  finally {db.close();}
}
export function allows(config,mode) {
  if(config?.runtime?.mode!=='live'||!config.features?.bilibili)return false;
  if(mode==='qr')return true; // An owner may sign in before enabling background work.
  if(!config.runtime.enabled)return false;
  if(mode==='like')return config.features.likes===true;
  if(mode==='mention_reply')return config.features.comments===true&&config.bilibili?.mention_replies===true;
  if(mode==='comment')return config.features.comments===true;
  return true;
}
export function requirePolicy(directory,mode,environment=process.env) {
  if(!allows(policy(directory,environment),mode))throw Error('configured_action_disabled');
}
