"""Read local provider metadata only. Never request a model or return credentials."""
from urllib.parse import urlsplit


def provider_catalog(context):
    getter=getattr(context,'get_all_providers',None)
    providers=getter() if callable(getter) else []
    items=[]
    for provider in providers:
        try:
            metadata=provider.meta();ident=str(metadata.id)
            client=getattr(provider,'client',None)
            model=provider.get_model();url=str(getattr(client,'base_url','')).rstrip('/')
            parsed=urlsplit(url)
            compatible=bool(client and hasattr(getattr(client,'chat',None),'completions') and isinstance(model,str)
                and parsed.scheme in {'http','https'} and parsed.hostname and not (parsed.username or parsed.password or parsed.query or parsed.fragment))
            items.append({'id':ident,'name':str(getattr(metadata,'display_name','') or ident),'model':model if isinstance(model,str) else '',
                'base_url':url if compatible else '', 'compatible':compatible})
        except (AttributeError,TypeError,ValueError):continue
    return {'items':items,'local_only':True}
