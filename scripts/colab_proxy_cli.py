"""Colab CLI entry point with scoped WebSocket proxy authentication.

google-colab-cli 0.8 passes extra_params to jupyter-kernel-client 0.9, whose
WebSocket builder ignores those parameters and does not forward HTTP headers.
Keep the upstream command behavior, but include the same runtime proxy token
in kernel WebSocket authentication. Never log URLs or credentials.
"""
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def proxy_auth(url, headers=None):
    parts=urlsplit(url)
    params=dict(parse_qsl(parts.query))
    token=params.get('colab-runtime-proxy-token') or params.get('token')
    if not parts.path.endswith('/channels') or not token:
        return url,headers
    params['colab-runtime-proxy-token']=token
    params.setdefault('authuser','0')
    extra={'X-Colab-Client-Agent':'colab-cli','X-Colab-Runtime-Proxy-Token':token}
    if isinstance(headers,list):
        headers=[*headers,*(k+': '+v for k,v in extra.items())]
    else:headers={**(headers or {}),**extra}
    return urlunsplit(parts._replace(query=urlencode(params))),headers


def main():
    import websocket
    from colab_cli.cli import main as cli
    original=websocket.WebSocketApp
    def authenticated(url,*args,**kwargs):
        url,kwargs['header']=proxy_auth(url,kwargs.get('header'))
        return original(url,*args,**kwargs)
    websocket.WebSocketApp=authenticated
    cli()


if __name__=='__main__':main()
