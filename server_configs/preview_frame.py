from fastapi import APIRouter
from fastapi.responses import HTMLResponse

FRAME_PATH = "/preview-frame"
NETWORK_SOURCES = "https:"
SOCKET_SOURCES = "wss:"

FRAME_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Code preview</title>
<style>html,body{margin:0;height:100%;overflow:hidden}iframe{display:block;border:0;width:100%;height:100%;background:#fff}</style>
</head>
<body>
<script>
(function () {
  var ran = false;
  addEventListener('message', function (event) {
    var data = event.data;
    if (ran || event.source !== parent || !data || data.type !== 'starfire-preview-run' || typeof data.code !== 'string') return;
    ran = true;
    var output = document.createElement('iframe');
    output.setAttribute('sandbox', 'allow-scripts');
    output.title = 'Preview output';
    output.srcdoc = data.code;
    document.body.appendChild(output);
  });
  parent.postMessage({ type: 'starfire-preview-ready' }, '*');
  setInterval(function () { parent.postMessage({ type: 'starfire-preview-alive' }, '*'); }, 500);
})();
</script>
</body>
</html>
"""


def frame_policy(network: bool) -> str:
    online = f" {NETWORK_SOURCES}" if network else ""
    return "; ".join([
        "sandbox allow-scripts",
        "default-src 'none'",
        f"script-src 'unsafe-inline' 'unsafe-eval'{online}",
        f"style-src 'unsafe-inline'{online}",
        f"img-src data: blob:{online}",
        f"media-src data: blob:{online}",
        f"font-src data:{online}",
        f"connect-src {NETWORK_SOURCES} {SOCKET_SOURCES}" if network else "connect-src 'none'",
        "frame-src 'none'",
        "worker-src 'none'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'self'",
        "webrtc 'block'",
    ])


def frame_headers(network: bool) -> dict[str, str]:
    return {
        "Content-Security-Policy": frame_policy(network),
        "X-Frame-Options": "SAMEORIGIN",
        "X-DNS-Prefetch-Control": "off",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
    }


router = APIRouter()


@router.get(FRAME_PATH)
def preview_frame(network: str = ""):
    return HTMLResponse(FRAME_PAGE, headers=frame_headers(network == "on"))
