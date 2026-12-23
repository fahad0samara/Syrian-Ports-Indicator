import json, sqlite3, pathlib
R=pathlib.Path(__file__).resolve().parents[1]
def test_db():
 c=sqlite3.connect(R/'data/ports.db')
 assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
 assert c.execute('select count(distinct portid) from daily').fetchone()[0]==3
 assert c.execute('select count(*) from daily').fetchone()[0]>=8000
def test_2025_total():
 s=json.loads((R/'data/summary.json').read_text())
 assert sum(v.get('2025',0) for v in s['yearly_portcalls'].values())==815
def test_honest_site():
 h=(R/'site/index.html').read_text()
 assert 'مرئية بـAIS' in h and 'بانياس' in h and 'IMF, PortWatch' in h
