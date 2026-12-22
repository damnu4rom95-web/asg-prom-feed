"""Разведка Автоновы (autonovad.ua) с GitHub-раннера: пускает ли сайт без браузера.
Печатает только статусы, размеры и количества (без закупочных цен: лог публичный)."""
import http.cookiejar, json, os, sys, time, urllib.request, urllib.error

JAR = http.cookiejar.CookieJar()
OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(JAR))

CAT = 'https://catalogue-api.autonovad.ua'
AUTH = 'https://ucb-ext.prod.cp.autonovad.ua'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0 Safari/537.36')


def req(url, data=None, token=None):
    h = {'User-Agent': UA, 'Accept': 'application/json',
         'Origin': 'https://autonovad.ua', 'Referer': 'https://autonovad.ua/'}
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h['Content-Type'] = 'application/json'
    if token:
        h['Authorization'] = f'Bearer {token}'
    r = urllib.request.Request(url, data=body, headers=h, method='POST' if body else 'GET')
    t0 = time.time()
    try:
        with OPENER.open(r, timeout=60) as resp:
            raw = resp.read()
            return resp.status, raw, time.time() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read(), time.time() - t0
    except Exception as e:
        return -1, str(e).encode(), time.time() - t0


def show(name, st, raw, dt):
    head = raw[:160].decode('utf-8', 'replace').replace('\n', ' ')
    cf = b'cloudflare' in raw[:3000].lower() or b'cf-chl' in raw[:3000]
    print(f'{name}: HTTP {st}, {len(raw)} B, {dt:.1f}s, cloudflare-page={cf} :: {head if st != 200 else ""}')


def summary_offers(raw):
    try:
        j = json.loads(raw)
    except Exception:
        return 'не JSON'
    out = []
    for k in ('offers', 'branchOffers', 'supplierOffers'):
        lst = j.get(k) or []
        whs = {}
        for o in lst:
            w = (o.get('warehouse') or {}).get('name', '?')
            whs[w] = whs.get(w, 0) + 1
        out.append(f'{k}={len(lst)} склады={dict(list(whs.items())[:8])}')
    return '; '.join(out)


def main():
    st, raw, dt = req(CAT + '/api/category-projections/tree'); show('дерево категорий', st, raw, dt)
    st, raw, dt = req(CAT + '/api/projections/by-category/categories/avtomasla'); show('категория масла', st, raw, dt)
    if st == 200:
        j = json.loads(raw); print('  всего товаров в категории:', j['page']['totalCount'])
    st, raw, dt = req(CAT + '/api/products?code=03n115562b&page=1&itemsPerPage=30'); show('поиск по номеру', st, raw, dt)
    st, raw, dt = req(CAT + '/api/products/03N115562B_1/offers'); show('предложения (гость)', st, raw, dt)
    if st == 200:
        print('  ', summary_offers(raw))
    # 20 запросов подряд — нет ли лимита
    ok = 0; t0 = time.time()
    for _ in range(20):
        s, _, _ = req(CAT + '/api/products/194478_43/offers'); ok += s == 200
    print(f'20 запросов подряд: OK {ok}/20 за {time.time()-t0:.1f}s')

    login, pwd = os.environ.get('AN_LOGIN', ''), os.environ.get('AN_PASSWORD', '')
    if not (login and pwd):
        print('Секретов AN_LOGIN/AN_PASSWORD нет — вход не проверяю.')
        return
    st, raw, dt = req(AUTH + '/api/login', {'login': login, 'password': pwd})
    print(f'вход: HTTP {st}, {len(raw)} B, {dt:.1f}s')
    token = ''
    try:
        j = json.loads(raw); token = j.get('token', ''); print('  ключи ответа:', list(j)[:10], 'token:', bool(token))
    except Exception:
        print('  ответ не JSON:', raw[:200])
    if not token:
        return
    print('  cookies после входа:', sorted({c.name + '@' + c.domain for c in JAR}))
    if not any(c.name == 'token' for c in JAR):
        JAR.set_cookie(http.cookiejar.Cookie(0, 'token', token, None, False, '.autonovad.ua', True, True, '/', True,
                                             True, None, False, None, None, {}))
    st, raw, dt = req(AUTH + '/api/profile', token=token); show('профиль', st, b'' if st == 200 else raw, dt)
    st, raw, dt = req(CAT + '/api/products/03N115562B_1/offers', token=token); show('предложения (вход)', st, raw, dt)
    if st == 200:
        print('  ', summary_offers(raw))


if __name__ == '__main__':
    main()
