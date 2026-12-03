"""Actualiza products.json leyendo la Tiendanube de Verdún (verdun.mitiendanube.com).

- Precios, ofertas, variantes y qué productos están publicados: se leen de las
  páginas del catálogo de la tienda (lo mismo que ve un cliente).
- Descripción, categoría, edad y foto: se conservan del products.json anterior;
  para productos nuevos se completan con el catálogo de Facebook si está, o se deducen.
Si algo sale mal, no toca products.json y la página sigue con el catálogo anterior.
Lo corre GitHub Actions todos los días (.github/workflows/actualizar.yml)."""
import gzip, html, json, re, sys, time, urllib.request, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

TIENDA = 'https://verdun.mitiendanube.com'
FEED = TIENDA + '/fb_catalog.xml'
OUT = 'products.json'
DIAG = 'diagnostico.txt'
CDN = 'https://dcdn-us.mitiendanube.com/stores/001/396/399/products/'
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15'

def bajar(url, intentos=3):
    for k in range(intentos):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'es-AR,es;q=0.9'})
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
            if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
            return raw
        except Exception as e:
            if k == intentos - 1: raise
            time.sleep(2 + 3 * k)

# ---------------- utilidades de texto ----------------
SMALL = {'de','del','la','las','el','los','y','e','o','u','en','con','para','por','a','al','un','una','sin','mi','tu'}
def tc(s):
    w = s.lower().split(); r = []
    for i, x in enumerate(w):
        if i and x in SMALL: r.append(x)
        elif re.fullmatch(r'[ivx]+', x) and len(x) < 4: r.append(x.upper())
        else: r.append(x[:1].upper() + x[1:])
    return ' '.join(r)
def fix(s): return html.unescape(s or '').replace('Ń','Ñ').replace('ń','ñ').strip()
def txt(h, n=220):
    t = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', h or '', flags=re.S | re.I)
    t = re.sub(r'<[^>]+>', ' ', t); t = html.unescape(t); t = re.sub(r'\s+', ' ', t).strip()
    return t if n is None else t[:n] + ('…' if len(t) > n else '')
def precio_txt(s):
    """'$15.500,00' -> 15500"""
    m = re.search(r'\d[\d.,]*', s or '')
    if not m: return 0
    v = m.group(0)
    if ',' in v and '.' in v:
        v = v.replace('.', '').replace(',', '.') if v.rfind(',') > v.rfind('.') else v.replace(',', '')
    elif ',' in v: v = v.replace(',', '.') if len(v.split(',')[-1]) <= 2 else v.replace(',', '')
    elif v.count('.') >= 1 and len(v.split('.')[-1]) == 3: v = v.replace('.', '')
    try: return round(float(v))
    except ValueError: return 0

# ---------------- categorías y edades ----------------
CN = {'LIBROS':'Libros','JUEGOS Y JUGUETES':'Juegos y juguetes','PAPELERÍA BONITA':'Papelería bonita','PRIMERA INFANCIA':'Primera infancia',
      'A PINTAR':'A pintar','DECO':'Deco','CARTUCHERAS':'Cartucheras','ARTE Y CREATIVIDAD':'Arte y creatividad','PARA EL AGUA':'Para el agua',
      'KITS CREATIVOS':'Kits creativos','AIRE LIBRE':'Aire libre','MAGNÉTICOS':'Magnéticos','COMICS':'Cómics','CAMBIADOR':'Primera infancia'}
def norm_cat(x): return re.sub(r'[^A-ZÁÉÍÓÚÑ ]', '', x.upper()).strip()
CNN = {norm_cat(k): v for k, v in CN.items()}
KW = [('Libros', r'\blibro|cuento|novela|editorial|sigmar|catapulta|guadal|v ?y ?r\b|planeta|norma|abrazando|librum'),
      ('Juegos y juguetes', r'juego|rompecabeza|puzzle|memotest|encastre|muñec|peluche|bloques|cartas'),
      ('A pintar', r'pintar|colorear|crayon|lápic|lapic|marcador|acuarela|témpera|tempera|lámina|lamina'),
      ('Papelería bonita', r'cuaderno|libreta|agenda|lapicera|birome|resaltador|stickers?')]
def adivinar_cat(nombre):
    low = nombre.lower()
    for c, rx in KW:
        if re.search(rx, low): return c
    return 'Más cosas'

def b(age): return 0 if age < 3 else 1 if age < 6 else 2 if age < 9 else 3 if age < 13 else 4
def span(lo, hi):
    m = 0
    for i in range(b(lo), b(hi) + 1): m |= 1 << i
    return m
R_RANGE = re.compile(r'(\d{1,2})\s*(?:a|-|al|y)\s*(\d{1,2})\s*años', re.I)
R_MIN = re.compile(r'(?:\+|más de|mayores de|desde(?: los)?|a partir de(?: los)?|edad(?: recomendada)?:?)\s*(\d{1,2})\s*(años|meses|m\b)?', re.I)
R_MES = re.compile(r'(\d{1,2})\s*meses', re.I)
R_NAME = re.compile(r'\b(\d{1,2})\s*-\s*(\d{1,2})\b')
R_PZ = re.compile(r'(\d{1,4})\s*(?:piezas|pzs|pz)\b', re.I)
A02, A35, A68, A912, A12 = 1, 2, 4, 8, 16
SUB = {'Para los Mas Chiquitos':A02|A35,'Sensoriales':A02,'De Agua':A02,'Libros Sensoriales':A02,'Sonajero':A02,'Sonajeros':A02,'Play Mats':A02,
       'Mantas':A02,'Muñecos Apego':A02,'Libros Primera Infancia':A02|A35,'Encastre':A02|A35,'Juguetes de Tela':A02|A35,'Muñecos de Tela':A02|A35,
       'Juguetes de Madera':A02|A35,'Cubos':A02|A35,'Imprenta Mayúscula':A35|A68,'Emociones':A35|A68,'Familia':A35|A68,'Amistad':A35|A68,
       'Miedos':A35|A68,'Cuentos para Dormir':A35|A68,'Con Stickers':A35|A68,'Halloween':A35|A68,'Navidad':A35|A68,'Inclusión':A35|A68,
       'Esi':A35|A68,'Solapas':A35|A68,'Creativos':A35|A68,'Humor':A68|A912,'Medio Ambiente':A68|A912,'Aprendizaje':A35|A68,
       'Informativos para Niños Curiosos':A68|A912,'Inglés':A35|A68,'Novelas Infantiles':A68|A912,'Novelas Juveniles':A12,'Misterio':A912|A12,
       'Clásicos':A912|A12,'Didacticos':A35|A68,'Memotest':A35|A68,'Cartas':A68|A912,'Juegos de Mesa':A68|A912,'Sets Artistas':A68|A912,
       'Slime':A68|A912,'Kit Arte':A68|A912,'Diarios Intimos':A912|A12,'Agendas':A12,'Laminas':A35|A68}
CATA = {'Primera infancia':A02,'A pintar':A35|A68|A912,'Kits creativos':A68|A912,'Arte y creatividad':A68|A912,'Cómics':A912|A12,'Para el agua':A02|A35}
def edades(p, full):
    text = (full or '') + ' ' + p['n']
    m = R_RANGE.search(text)
    if m and int(m[1]) <= int(m[2]) <= 99: return span(int(m[1]), min(int(m[2]), 14))
    m = R_MIN.search(text)
    if m:
        n = int(m[1]) / (12 if m[2] and m[2].lower().startswith('m') else 1)
        if n <= 16: return span(n, n + 5)
    m = R_MES.search(text)
    if m and int(m[1]) <= 36: return span(int(m[1]) / 12, 2)
    m = R_NAME.search(p['n'])
    if m and int(m[1]) < int(m[2]) <= 14: return span(int(m[1]), int(m[2]))
    if p.get('s') == 'Rompecabezas':
        m = R_PZ.search(text)
        if m:
            n = int(m[1]); return A35 if n <= 30 else A68 if n <= 150 else A912 if n <= 500 else A12
    a = SUB.get(p.get('s'), 0) or CATA.get(p['c'], 0)
    if not a and p['c'] == 'Libros' and re.search(r'cartone|cartoné|bebé|bebe', text, re.I): a = A02 | A35
    return a

def imagen(u):
    u = re.split(r'[\s,]+', (u or '').strip())[0]
    if u.startswith('//'): u = 'https:' + u
    if u and not u.startswith(('http', '/')) and not u.endswith('~'):
        m = re.match(r'(.+?)-(?:\d+-\d+|\d+-0)\.(?:webp|jpg|jpeg|png)$', u)
        if m: return m.group(1) + '~'
    if u.startswith(CDN):
        core = u[len(CDN):].split('?')[0]
        m = re.match(r'(.+?)-(?:\d+-\d+|\d+-0)\.(?:webp|jpg|jpeg|png)$', core)
        return m.group(1) + '~' if m else core
    return u

# ---------------- 1) catálogo de la tienda (precios reales) ----------------
R_ITEM = re.compile(r'<div[^>]+class="[^"]*js-item-product[^"]*"', re.I)
R_LINK = re.compile(r'href="(?:https?://[^"/]+)?/productos/([^/"?#]+)/?[^"]*"', re.I)
R_VARS = re.compile(r'data-variants\s*=\s*(["\'])(.*?)\1', re.S | re.I)
R_PDP = re.compile(r'data-product-price\s*=\s*"(\d+)"', re.I)
R_PRICE = re.compile(r'class="[^"]*js-price-display[^"]*"[^>]*>([^<]*)<', re.I)
R_COMP = re.compile(r'class="[^"]*js-compare-price-display[^"]*"([^>]*)>([^<]*)<', re.I)
R_NAME_T = re.compile(r'<a[^>]+/productos/[^"]*"[^>]*title="([^"]+)"', re.I)
R_NAME_C = re.compile(r'class="[^"]*(?:js-item-name|item-name)[^"]*"[^>]*>\s*([^<]+?)\s*<', re.I)
R_IMG = re.compile(r'((?:https?:)?//[a-z0-9.-]*mitiendanube\.com/stores/[^\s"\',]*/products/[^\s"\',]+)', re.I)

def bloques(pagina):
    cortes = [m.start() for m in R_ITEM.finditer(pagina)]
    if cortes:
        return [pagina[a:b] for a, b in zip(cortes, cortes[1:] + [len(pagina)])]
    # plan B: un bloque por cada link distinto a un producto
    links = list(R_LINK.finditer(pagina)); out = []; vistos = set()
    for i, m in enumerate(links):
        if m.group(1) in vistos: continue
        vistos.add(m.group(1)); out.append(pagina[max(0, m.start() - 3000): m.start() + 4000])
    return out

def leer_item(bl):
    m = R_LINK.search(bl)
    if not m: return None
    it = {'id': m.group(1).lower()}
    nm = R_NAME_T.search(bl) or R_NAME_C.search(bl)
    it['n'] = fix(nm.group(1)) if nm else ''
    var = []
    mv = R_VARS.search(bl)
    if mv:
        try:
            data = json.loads(html.unescape(mv.group(2)))
            for v in data if isinstance(data, list) else []:
                disp = v.get('available', True) is not False and (v.get('stock') is None or v.get('stock') != 0)
                pr = v.get('price_number') or precio_txt(v.get('price_short') or v.get('price_long'))
                cp = v.get('compare_at_price_number') or precio_txt(v.get('compare_at_price_short'))
                nombre = ' / '.join(fix(str(v[k])) for k in ('option0', 'option1', 'option2') if v.get(k))
                var.append({'n': nombre, 'p': round(float(pr or 0)), 'c': round(float(cp or 0)), 'ok': disp,
                            'img': v.get('image_url') or ''})
        except (ValueError, TypeError):
            var = []
    if not var:
        pr = 0
        mp = R_PDP.search(bl)
        if mp: pr = round(int(mp.group(1)) / 100)
        if not pr:
            mt = R_PRICE.search(bl)
            if mt: pr = precio_txt(mt.group(1))
        cp = 0
        mc = R_COMP.search(bl)
        if mc and 'display:none' not in mc.group(1).replace(' ', ''): cp = precio_txt(mc.group(2))
        sin = False
        for ms in re.finditer(r'<([a-z]+)([^>]*)>\s*(?:sin stock|agotado)\s*<', bl, re.I):
            if not re.search(r'display:\s*none|\bhidden\b', ms.group(2), re.I): sin = True
        if pr: var = [{'n': '', 'p': pr, 'c': cp, 'ok': not sin, 'img': '', 'plano': True}]
    it['var'] = var
    mi = R_IMG.search(bl)
    it['img'] = (var[0]['img'] if var and var[0]['img'] else '') or (mi.group(1) if mi else '')
    return it

def leer_pagina(n):
    try:
        return n, bajar(f'{TIENDA}/productos/?page={n}&mpage={n}').decode('utf-8', 'replace')
    except Exception as e:
        print(f'  página {n}: error {e}'); return n, ''

def leer_tienda():
    items, orden, diag = {}, [], []
    n, vacias = 1, 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        while vacias < 2 and n < 1500:
            lote = list(ex.map(leer_pagina, range(n, n + 8)))
            n += 8
            for num, pag in lote:
                if num == 1: diag.append(pag)
                nuevos = 0
                for bl in bloques(pag):
                    it = leer_item(bl)
                    if it and it['id'] not in items:
                        items[it['id']] = it; orden.append(it['id']); nuevos += 1
                        if len(diag) < 3 and it['id']: diag.append(bl[:30000])
                vacias = vacias + 1 if nuevos == 0 else 0
            time.sleep(0.5)
    print(f'Tienda: {len(items)} productos leídos en {n - 1} páginas.')
    return items, orden, diag

# ---------------- 2) catálogo de Facebook (solo para datos de productos nuevos) ----------------
def leer_feed():
    try:
        root = ET.fromstring(bajar(FEED))
    except Exception as e:
        print('Catálogo de Facebook no disponible:', e); return {}
    loc = lambda t: t.rsplit('}', 1)[-1].lower()
    out = {}
    for el in root.iter():
        if loc(el.tag) not in ('item', 'entry'): continue
        d = {loc(c.tag): (c.text or '').strip() for c in el}
        m = re.search(r'/productos/([^/?#]+)', d.get('link', ''))
        if m: out.setdefault(m.group(1).lower(), d)
    print(f'Catálogo de Facebook: {len(out)} productos (solo se usa para descripción y categoría de los nuevos).')
    return out

# ---------------- armado ----------------
def main():
    try:
        viejo = {p['id']: p for p in json.load(open(OUT, encoding='utf-8'))}
    except Exception:
        viejo = {}
    items, orden, diag = leer_tienda()
    con_precio = sum(1 for i in items.values() if i['var'])
    with open(DIAG, 'w', encoding='utf-8') as f:
        f.write(f'Leídos {len(items)} productos, {con_precio} con precio, {sum(1 for i in items.values() if i["img"])} con foto, '
                f'{sum(1 for i in items.values() if i["var"] and not any(v["ok"] for v in i["var"]))} sin stock.\n\n' + '\n\n=====\n\n'.join(d[:30000] for d in diag[1:3]) +
                '\n\n===== comienzo de la página 1 =====\n' + (diag[0][:4000] if diag else ''))
    minimo = max(200, int(len(viejo) * 0.5))
    if con_precio < minimo:
        sys.exit(f'Solo leí {con_precio} productos con precio (esperaba al menos {minimo}). No toco el catálogo. Ver {DIAG}.')
    feed = leer_feed() if any(i not in viejo for i in items) else {}
    res = []
    for pid in orden:
        it = items[pid]
        vs = [v for v in it['var'] if v['ok'] and v['p'] > 0]
        if not vs: continue
        prev = viejo.get(pid, {})
        o = {'id': pid}
        if prev:
            o['n'] = prev['n']; o['c'] = prev['c']; o['s'] = prev.get('s', '')
            if prev.get('d'): o['d'] = prev['d']
            full = prev.get('d', '')
        else:
            fd = feed.get(pid, {})
            o['n'] = tc(it['n'] or fix(fd.get('title', '')) or pid.replace('-', ' '))
            partes = [x.strip() for x in fix(fd.get('product_type', '')).split('>')] if fd.get('product_type') else []
            cat = CNN.get(norm_cat(partes[0]), '') if partes else ''
            o['c'] = cat or adivinar_cat(o['n']); o['s'] = tc(partes[1]) if cat and len(partes) > 1 else ''
            full = txt(fd.get('description', ''), None)
            if len(full) > 12: o['d'] = full[:220] + ('…' if len(full) > 220 else '')
        pv = prev.get('v')
        if len(vs) == 1 and vs[0].get('plano') and pv and len({x[-1] if len(x) > 2 else x[1] for x in pv}) == 1:
            # la lista no trae variantes: conservo los nombres y les pongo el precio nuevo
            v0 = vs[0]
            o['v'] = [[x[0], v0['c'], v0['p']] if v0['c'] > v0['p'] else [x[0], v0['p']] for x in pv]
            o['p'] = min(x[1] for x in o['v'])
        elif len(vs) == 1 and (len(it['var']) == 1 or not vs[0]['n']):
            o['p'] = vs[0]['p']
            if vs[0]['c'] > vs[0]['p']: o['p'], o['o'] = vs[0]['c'], vs[0]['p']
        else:
            o['v'] = []
            for k, v in enumerate(vs):
                nombre = tc(v['n']) if v['n'] else f'Opción {k + 1}'
                o['v'].append([nombre, v['c'], v['p']] if v['c'] > v['p'] else [nombre, v['p']])
            o['p'] = min(x[1] for x in o['v'])
        img = imagen(it['img']) or imagen(prev.get('i'))
        if img: o['i'] = img
        a = prev.get('a') if prev else edades(o, full)
        if a: o['a'] = a
        if prev.get('x') or re.search(r'navidad|navideñ|papá noel|papa noel|reyes magos|pesebre', o['n'] + ' ' + o['s'], re.I): o['x'] = 1
        res.append(o)
    if len(res) < minimo:
        sys.exit(f'Solo quedaron {len(res)} productos publicados (esperaba al menos {minimo}). No toco el catálogo. Ver {DIAG}.')
    vistos = {}
    for o in res:
        if o['id'] in vistos: vistos[o['id']] += 1; o['id'] += '-' + str(vistos[o['id']])
        else: vistos[o['id']] = 1
    nuevos = sum(1 for o in res if o['id'] not in viejo)
    cambios = sum(1 for o in res if o['id'] in viejo and (o.get('p'), o.get('o'), o.get('v')) != (viejo[o['id']].get('p'), viejo[o['id']].get('o'), viejo[o['id']].get('v')))
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('[\n' + ',\n'.join(json.dumps(o, ensure_ascii=False, separators=(',', ':')) for o in res) + '\n]\n')
    print(f'Listo: {len(res)} productos publicados, {cambios} con precio cambiado, {nuevos} nuevos, {len(viejo) - sum(1 for o in res if o["id"] in viejo)} dados de baja.')

if __name__ == '__main__':
    main()
