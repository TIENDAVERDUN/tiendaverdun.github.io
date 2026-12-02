"""Actualiza products.json desde el catálogo público de la Tiendanube de Verdún.
Lo corre GitHub Actions todos los días (ver .github/workflows/actualizar.yml).
Si algo sale mal, no toca products.json y la página sigue mostrando el catálogo anterior."""
import gzip, html, json, re, sys, urllib.request, xml.etree.ElementTree as ET
from collections import OrderedDict

FEED = 'https://verdun.mitiendanube.com/fb_catalog.xml'
OUT = 'products.json'
CDN = 'https://dcdn-us.mitiendanube.com/stores/001/396/399/products/'

# ---------- descarga ----------
def bajar(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (VerdunSync)', 'Accept-Encoding': 'gzip'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()

# ---------- utilidades ----------
SMALL = {'de','del','la','las','el','los','y','e','o','u','en','con','para','por','a','al','un','una','sin','mi','tu'}
def tc(s):
    w = s.lower().split(); r = []
    for i, x in enumerate(w):
        if i and x in SMALL: r.append(x)
        elif re.fullmatch(r'[ivx]+', x) and len(x) < 4: r.append(x.upper())
        else: r.append(x[:1].upper() + x[1:])
    return ' '.join(r)
def fix(s): return (s or '').replace('Ń','Ñ').replace('ń','ñ').strip()
def txt(h, n=220):
    t = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', h or '', flags=re.S | re.I)
    t = re.sub(r'<[^>]+>', ' ', t); t = html.unescape(t); t = re.sub(r'\s+', ' ', t).strip()
    return t if n is None else t[:n] + ('…' if len(t) > n else '')
def precio(s):
    m = re.search(r'[\d.,]+', s or '')
    if not m: return 0
    v = m.group(0)
    if ',' in v and '.' in v:  # 12,345.00 o 12.345,00
        v = v.replace(',', '') if v.rfind('.') > v.rfind(',') else v.replace('.', '').replace(',', '.')
    elif ',' in v: v = v.replace(',', '.') if len(v.split(',')[-1]) <= 2 else v.replace(',', '')
    try: return round(float(v))
    except ValueError: return 0

CN = {'LIBROS':'Libros','JUEGOS Y JUGUETES':'Juegos y juguetes','PAPELERÍA BONITA':'Papelería bonita','PRIMERA INFANCIA':'Primera infancia',
      'A PINTAR!':'A pintar','DECO':'Deco','CARTUCHERAS':'Cartucheras','ARTE Y CREATIVIDAD':'Arte y creatividad','PARA EL AGUA':'Para el agua',
      'KITS CREATIVOS':'Kits creativos','AIRE LIBRE':'Aire libre','MAGNÉTICOS':'Magnéticos','COMICS':'Cómics','CAMBIADOR':'Primera infancia'}
def norm_cat(x): return re.sub(r'[^A-ZÁÉÍÓÚÑ ]', '', x.upper()).strip()
CNN = {norm_cat(k): v for k, v in CN.items()}
KW = [('Libros', r'\blibro|cuento|novela|editorial|sigmar|catapulta|guadal|v ?y ?r\b|planeta|norma|abrazando|librum'),
      ('Juegos y juguetes', r'juego|rompecabeza|puzzle|memotest|encastre|muñec|peluche|bloques|cartas'),
      ('A pintar', r'pintar|colorear|crayon|lápic|lapic|marcador|acuarela|témpera|tempera'),
      ('Papelería bonita', r'cuaderno|libreta|agenda|lapicera|birome|resaltador|stickers?')]

# ---------- edades (mismo criterio que la versión anterior) ----------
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
def explicit(name, text):
    m = R_RANGE.search(text)
    if m:
        lo, hi = int(m[1]), int(m[2])
        if lo <= hi <= 99: return span(lo, min(hi, 14))
    m = R_MIN.search(text)
    if m:
        n = int(m[1])
        if m[2] and m[2].lower().startswith('m'): n = n / 12
        if n <= 16: return span(n, n + 5)
    m = R_MES.search(text)
    if m and int(m[1]) <= 36: return span(int(m[1]) / 12, 2)
    m = R_NAME.search(name)
    if m and int(m[1]) < int(m[2]) <= 14: return span(int(m[1]), int(m[2]))
    return 0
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
    text = full + ' ' + p['n']
    a = explicit(p['n'], text)
    if not a and p.get('s') == 'Rompecabezas':
        m = R_PZ.search(text)
        if m:
            n = int(m[1]); a = A35 if n <= 30 else A68 if n <= 150 else A912 if n <= 500 else A12
    if not a: a = SUB.get(p.get('s'), 0)
    if not a: a = CATA.get(p['c'], 0)
    if not a and p['c'] == 'Libros' and re.search(r'cartone|cartoné|bebé|bebe', text, re.I): a = A02 | A35
    return a

# ---------- lectura del catálogo ----------
def local(tag): return tag.rsplit('}', 1)[-1].lower()
def items(root):
    for el in root.iter():
        if local(el.tag) in ('item', 'entry'):
            d = {}
            for c in el:
                k = local(c.tag)
                v = (c.text or '').strip()
                if k == 'link' and not v: v = c.get('href', '')
                if k in d and v: d[k] += '\n' + v
                elif v or k not in d: d[k] = v
            yield d

def slug_de(link, fallback):
    m = re.search(r'/productos/([^/?#]+)', link or '')
    return m.group(1).lower() if m else re.sub(r'[^a-z0-9]+', '-', fallback.lower()).strip('-')

def imagen(u):
    u = (u or '').split('\n')[0].strip()
    if u.startswith(CDN):
        core = u[len(CDN):]
        m = re.match(r'(.+?)-(?:\d+-\d+|480-0|640-0|1024-1024)\.(?:webp|jpg|jpeg|png)$', core)
        if m: return m.group(1) + '~'
        return core
    return u

def main():
    raw = bajar(FEED)
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    root = ET.fromstring(raw)
    grupos = OrderedDict()
    for it in items(root):
        disp = (it.get('availability') or 'in stock').lower().replace('_', ' ')
        if 'out of stock' in disp: continue
        titulo = fix(html.unescape(it.get('title', '')))
        if not titulo: continue
        key = it.get('item_group_id') or it.get('id') or titulo
        grupos.setdefault(key, []).append((titulo, it))
    res = []
    for key, vs in grupos.items():
        titulo, it = vs[0]
        base = titulo
        if len(vs) > 1:  # el nombre común de todas las variantes
            pref = titulo
            for t, _ in vs[1:]:
                while pref and not t.startswith(pref): pref = pref[:-1]
            cut = max(pref.rfind(' - '), pref.rfind(' ('), pref.rfind(' / '))
            if len(pref) < min(len(t) for t, _ in vs):
                if cut > 0: pref = pref[:cut]
                elif not pref.endswith(' ') and ' ' in pref: pref = pref[:pref.rfind(' ')]
            base = re.sub(r'[\s(\-/,]+$', '', pref) or titulo
        tipo = fix(html.unescape(it.get('product_type', '')))
        partes = [x.strip() for x in tipo.split('>')] if tipo else []
        top = norm_cat(partes[0]) if partes else ''
        cat = CNN.get(top, '')
        sub = tc(partes[1]) if cat and len(partes) > 1 else ''
        if not cat:
            low = base.lower(); cat = 'Más cosas'
            for c, rx in KW:
                if re.search(rx, low): cat = c; break
        full = txt(it.get('description', ''), None)
        o = {'id': slug_de(it.get('link'), base), 'n': tc(base), 'c': cat, 's': sub}
        if len(full) > 12: o['d'] = full[:220] + ('…' if len(full) > 220 else '')
        var = []
        for t, v in vs:
            p, s = precio(v.get('price')), precio(v.get('sale_price'))
            if p <= 0: continue
            nombre = t[len(base):].strip(' -/,') if len(vs) > 1 else ''
            if nombre.startswith('(') and nombre.endswith(')'): nombre = nombre[1:-1].strip()
            nombre = nombre or ' / '.join(x for x in (v.get('color'), v.get('size'), v.get('pattern'), v.get('material')) if x)
            var.append([tc(fix(nombre)) if nombre else '', p] + ([s] if 0 < s < p else []))
        if not var: continue
        if len(var) == 1 and not var[0][0]:
            o['p'] = var[0][1]
            if len(var[0]) > 2: o['o'] = var[0][2]
        else:
            o['v'] = var; o['p'] = min(x[1] for x in var)
        img = imagen(it.get('image_link'))
        if img: o['i'] = img
        a = edades(o, full)
        if a: o['a'] = a
        if re.search(r'navidad|navideñ|papá noel|papa noel|reyes magos|pesebre', o['n'] + ' ' + o['s'], re.I): o['x'] = 1
        res.append(o)
    # ids únicos
    vistos = {}
    for o in res:
        if o['id'] in vistos:
            vistos[o['id']] += 1; o['id'] += '-' + str(vistos[o['id']])
        else: vistos[o['id']] = 1
    if len(res) < 200:
        sys.exit(f'Solo encontré {len(res)} productos: algo raro pasó, no toco el catálogo.')
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('[\n' + ',\n'.join(json.dumps(o, ensure_ascii=False, separators=(',', ':')) for o in res) + '\n]\n')
    print(f'Listo: {len(res)} productos, {sum(1 for o in res if "i" in o)} con foto, {sum(1 for o in res if "a" in o)} con edad.')

if __name__ == '__main__':
    main()
