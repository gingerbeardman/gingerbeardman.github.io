#!/usr/bin/env python3
"""Rank blog posts by Google Analytics views for the end of year post.

  python3 _tools/popular_posts.py [YEAR]            print both lists
  python3 _tools/popular_posts.py [YEAR] --write    update them in the recap post
  python3 _tools/popular_posts.py [YEAR] --csv FILE use a GA "Pages and screens" export

Config lives outside this public repo, in ~/.config/blog/:
  ga.env                 GA4_PROPERTY_ID=123456789
  ga-oauth-client.json   OAuth client (Desktop app) from Google Cloud Console
  ga-token.json          created on first sign-in (read-only Analytics access)
"""
import argparse, base64, collections, csv, datetime, hashlib, http.server, json, os
import re, secrets, sys, urllib.error, urllib.parse, urllib.request, webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONF = Path.home() / '.config/blog'
CLIENT, TOKEN = CONF / 'ga-oauth-client.json', CONF / 'ga-token.json'
SCOPE = 'https://www.googleapis.com/auth/analytics.readonly'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
POST_PATH = re.compile(r'/(\d{4})/(\d\d)/(\d\d)/([^/?#]+)')


def post(url, data, headers=None):
    with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}), timeout=60) as r:
        return json.load(r)


def form(**fields):
    return urllib.parse.urlencode(fields).encode()


def sign_in(client):
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if 'code' in query or 'error' in query:
                result.update(query)
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain')
            self.end_headers()
            self.wfile.write(b'Done. You can close this tab and return to the terminal.')

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
    redirect = f'http://127.0.0.1:{server.server_port}'
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    url = 'https://accounts.google.com/o/oauth2/v2/auth?' + form(
        client_id=client['client_id'], redirect_uri=redirect, response_type='code', scope=SCOPE,
        access_type='offline', prompt='consent', state=state,
        code_challenge=challenge, code_challenge_method='S256').decode()
    print('Opening browser to sign in. If nothing opens, visit:\n' + url, file=sys.stderr, flush=True)
    webbrowser.open(url)
    while not result:
        server.handle_request()
    server.server_close()
    if result.get('state') != state or 'code' not in result:
        sys.exit(f"Sign-in failed: {result.get('error', 'unexpected response')}")
    token = post(TOKEN_URL, form(
        client_id=client['client_id'], client_secret=client['client_secret'], code=result['code'],
        code_verifier=verifier, grant_type='authorization_code', redirect_uri=redirect))
    fd = os.open(TOKEN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump({'refresh_token': token['refresh_token']}, f)
    return token['access_token']


def access_token():
    if not CLIENT.exists():
        sys.exit(f'Missing {CLIENT}')
    client = json.loads(CLIENT.read_text()).get('installed')
    if not client:
        sys.exit('The OAuth client must be of type "Desktop app"')
    if TOKEN.exists():
        try:
            return post(TOKEN_URL, form(
                client_id=client['client_id'], client_secret=client['client_secret'],
                refresh_token=json.loads(TOKEN.read_text())['refresh_token'],
                grant_type='refresh_token'))['access_token']
        except urllib.error.HTTPError as e:
            if e.code != 400:
                raise
            print('Saved sign-in has expired.', file=sys.stderr)
    return sign_in(client)


def rows_from_ga(year):
    env = (CONF / 'ga.env').read_text()
    prop = re.search(r'^GA4_PROPERTY_ID=\D?(\d+)', env, re.M)
    if not prop:
        sys.exit('GA4_PROPERTY_ID missing from ga.env')
    headers = {'Authorization': 'Bearer ' + access_token(), 'Content-Type': 'application/json'}
    report = post(
        f'https://analyticsdata.googleapis.com/v1beta/properties/{prop[1]}:runReport',
        json.dumps({
            'dateRanges': [{'startDate': f'{year}-01-01', 'endDate': f'{year}-12-31'}],
            'dimensions': [{'name': 'pagePath'}],
            'metrics': [{'name': 'screenPageViews'}],
            'orderBys': [{'metric': {'metricName': 'screenPageViews'}, 'desc': True}],
            'limit': 100000}).encode(), headers)
    for row in report.get('rows', []):
        yield row['dimensionValues'][0]['value'], int(row['metricValues'][0]['value'])


def rows_from_csv(path):
    with open(path, encoding='utf-8-sig') as f:
        for row in csv.reader(f):
            if len(row) > 1 and row[0].startswith('/'):
                yield row[0], int(float(row[1]))


def load_posts():
    """Return {url: title} and {old url: url}, skipping the yearly recaps."""
    titles, aliases, slugs = {}, {}, collections.defaultdict(list)
    for path in ROOT.glob('_posts/**/*.md'):
        name = re.match(r'(\d{4})-(\d\d)-(\d\d)-(.+)\.md$', path.name)
        if not name or path.parent.name == 'summaries':
            continue
        front = path.read_text(encoding='utf-8').split('\n---')[0]
        # Jekyll builds the URL from the front matter date, which can differ from the filename
        date = re.search(r'^date:\s*[\'"]?(\d{4})-(\d\d)-(\d\d)', front, re.M)
        slug = re.sub(r'-{2,}', '-', name[4])  # as Jekyll does
        url = '/' + '/'.join((date or name).groups()[:3] + (slug,)) + '/'
        title = re.search(r'^title:\s*(.+)$', front, re.M)
        titles[url] = title[1].strip().strip('"\'') if title else name[4]
        slugs[slug].append(url)
        redirects = re.search(r'^redirect_from:(.*(?:\n\s*-.*)*)', front, re.M)
        for old in POST_PATH.finditer(redirects[1] if redirects else ''):
            aliases['/' + '/'.join(g.strip('\'"], ') for g in old.groups()) + '/'] = url
    return titles, aliases, {s: u[0] for s, u in slugs.items() if len(u) == 1}


def rank(rows):
    titles, aliases, slugs = load_posts()
    views = collections.Counter()
    for path, count in rows:
        match = POST_PATH.match(path)
        if match:
            url = '/' + '/'.join(match.groups()) + '/'
            url = url if url in titles else aliases.get(url) or slugs.get(match[4])
            if url:
                views[url] += count
    return titles, views.most_common()


def line(url, title, count, with_year):
    y, m, d = map(int, url.split('/')[1:4])
    date = f"{d} {datetime.date(y, m, d):%b}" + (f' {y}' if with_year else '')
    return f"- [{title}]({url}) ({date}) <!-- {f'{count / 1000:.1f}K' if count >= 1000 else count} -->"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('year', nargs='?', type=int, default=datetime.date.today().year)
    ap.add_argument('--csv')
    ap.add_argument('--write', action='store_true')
    ap.add_argument('-n', type=int, default=5, help='posts per list (default 5)')
    args = ap.parse_args()
    try:
        titles, ranked = rank(rows_from_csv(args.csv) if args.csv else rows_from_ga(args.year))
    except urllib.error.HTTPError as e:
        sys.exit(f'Google returned HTTP {e.code}: {e.read().decode()[:800]}')
    new = [r for r in ranked if r[0].startswith(f'/{args.year}/')][:args.n]
    old = [r for r in ranked if int(r[0][1:5]) < args.year][:args.n]
    if not new or not old:
        sys.exit('No matching posts in the report; nothing changed')
    lists = {'Most popular posts': [line(u, titles[u], c, False) for u, c in new],
             'Still going strong': [line(u, titles[u], c, True) for u, c in old]}
    for heading, lines in lists.items():
        print(f'## {heading}', *lines, '', sep='\n')
    if args.write:
        found = list(ROOT.glob(f'_posts/summaries/{args.year}-*-my-most-popular-posts-of-the-year.md'))
        if len(found) != 1:
            sys.exit(f'Expected one {args.year} recap post, found {len(found)}; nothing written')
        target = found[0]
        text = target.read_text(encoding='utf-8')
        for heading, lines in lists.items():
            # keep the heading and its intro sentence, replace the list below them
            text, n = re.subn(rf'(## {heading}\n[^\n]+\n)(?:(?:-|<!--)[^\n]*\n)*',
                              lambda m: m[1] + '\n'.join(lines) + '\n', text)
            if n != 1:
                sys.exit(f'Could not find the "{heading}" list; nothing written')
        target.write_text(text, encoding='utf-8')
        print(f'Updated {target.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
