from practice.market import contract, book

CID = "0x" + "1" * 64


def gamma():
    return dict(
        slug="btc-updown-5m-300",
        conditionId=CID,
        closed=False,
        active=True,
        acceptingOrders=True,
        enableOrderBook=True,
        endDate="1970-01-01T00:10:00Z",
        outcomes=["Down", "Up"],
        clobTokenIds=["22", "11"],
        feesEnabled=True,
        feeSchedule=dict(rate=".05", exponent=1),
    )


m = contract(gamma(), "btc", 300)


def depth(side="UP", price=50, size=10, now=350):
    return book(
        m,
        side,
        dict(
            market=CID,
            asset_id=m.token(side),
            tick_size=".01",
            timestamp=now * 1000,
            asks=[dict(price=price / 100, size=size)],
            bids=[dict(price=(price - 1) / 100, size=10)],
        ),
        now,
    )
