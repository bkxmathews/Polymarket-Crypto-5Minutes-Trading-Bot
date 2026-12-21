from .market import CLOB, winner, get
from .ledger import decode, event


def settle(store, oid, now, fetch=get):
    with store.tx(False) as db:
        p = db.execute("select * from portfolio_v3 where id=?", (oid,)).fetchone()
    if not p or not p["qty"] or p["pnl"] is not None or now < p["start"] + 300:
        return False
    m = decode(p)
    side = winner(m, fetch(CLOB + "markets/" + m.cid), now)
    if side is None:
        return False
    # Read the authoritative position again under the writer lock.
    # No sale can be counted twice, even across a restart.
    with store.tx() as db:
        p = db.execute("select * from portfolio_v3 where id=?", (oid,)).fetchone()
        pnl = (p["remaining"] if p["side"] == side else 0) + p["proceeds"] - p["spent"]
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
        coalesce(sum(coalesce(pnl,sale_pnl)),0) pnl,sum(fees+sale_fee) fees,count(*) filled
        from portfolio_v3 where qty>0 group by asset order by asset""")
    ]
