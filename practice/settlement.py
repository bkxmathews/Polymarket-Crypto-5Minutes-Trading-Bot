from .market import CLOB, winner, get
from .ledger import decode, event


def settle(store, oid, now, fetch=get):
    with store.tx(False) as db:
        p = db.execute("select * from positions where id=?", (oid,)).fetchone()
    if not p or not p["qty"] or p["pnl"] is not None or now < p["start"] + 300:
        return False
    m = decode(p)
    side = winner(m, fetch(CLOB + "markets/" + m.cid), now)
    if side is None:
        return False
    pnl = (p["qty"] if p["side"] == side else 0) - p["spent"]
    with store.tx() as db:
        if db.execute(
            "insert or ignore into results values(?,?,?,?,?)",
            (oid, now, side, pnl, "CLOB.closed.tokens.winner"),
        ).rowcount:
            event(db, "RESULT", oid + " " + side)
            return True
    return False


def stats(db):
    return [
        dict(r)
        for r in db.execute("""
        select asset,count(pnl) n,sum(case when side=winner then 1 else 0 end) wins,
        coalesce(sum(pnl),0) pnl,sum(fees) fees,count(*) filled
        from positions where qty>0 group by asset order by asset""")
    ]
