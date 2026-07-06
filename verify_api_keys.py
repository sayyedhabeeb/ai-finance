from backend.config.settings import get_settings
import urllib.request
import urllib.parse

s = get_settings()
print('polygon_present', bool((s.polygon_api_key or '').strip()))
print('gnews_present', bool((s.gnews_api_key or '').strip()))
print('polygon_key', repr(s.polygon_api_key))
print('gnews_key', repr(s.gnews_api_key))

try:
    url = 'https://api.polygon.io/v2/aggs/ticker/AAPL/prev?apiKey=' + urllib.parse.quote(s.polygon_api_key)
    with urllib.request.urlopen(url, timeout=20) as r:
        print('status', r.getcode())
        print(r.read(800).decode('utf-8', 'ignore'))
except Exception as e:
    print('polygon_error', type(e).__name__, e)
