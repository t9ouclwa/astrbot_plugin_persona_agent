"""Resolve a configured environment secret in memory for the managed provider only."""
from copy import deepcopy
import json,os
from pathlib import Path
from .store import Store


def configure_provider(root,workbench):
    value=Store(workbench).snapshot()['config'];model=value['model'];ident=value['connections']['provider_id']
    if value['runtime']['mode']!='live' or not ident or not model['name'] or not model['base_url'] or not os.environ.get(model['api_key_env']):return False
    path=Path(root)/'data/cmd_config.json';native=json.loads(path.read_text(encoding='utf-8-sig'))
    # An ID already configured manually is deliberately not replaced.
    if any(r.get('id')==ident and not r.get('_workbench_managed') for r in native['provider']):return False
    native['provider']=[r for r in native['provider'] if not r.get('_workbench_managed')]
    native['provider'].append({'id':ident,'provider':'openai','type':'openai_chat_completion','provider_type':'chat_completion','enable':True,
        'key':[],'api_base':model['base_url'],'model':model['name'],'timeout':120,'proxy':'','custom_headers':{},
        'modalities':['text','image'] if model['supports_images'] else ['text'],'_workbench_managed':True,'_workbench_key_env':model['api_key_env']})
    temporary=path.with_suffix('.new');temporary.write_text(json.dumps(native,ensure_ascii=False,indent=2));temporary.chmod(0o600);temporary.replace(path)
    from astrbot.core.provider.sources.openai_source import ProviderOpenAIOfficial
    original=ProviderOpenAIOfficial.__init__
    if getattr(original,'_workbench_environment',False):return True
    def initialize(self,provider_config,provider_settings):
        provider_config=deepcopy(provider_config)
        if provider_config.get('_workbench_managed'):
            secret=os.environ.get(provider_config['_workbench_key_env'],'')
            if not secret:raise ValueError('configured_model_environment_key_missing')
            provider_config['key']=[secret]
        return original(self,provider_config,provider_settings)
    initialize._workbench_environment=True;ProviderOpenAIOfficial.__init__=initialize
    return True
