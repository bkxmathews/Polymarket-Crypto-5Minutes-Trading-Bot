"""Additive migration. All monetary amounts and quantities are integers at scale 1e6."""

SCHEMA = """
create table if not exists forecasts(
 cid text, horizon integer, version text, market text not null, asset text, start integer,
 at real, band integer, up text, details text, primary key(cid,horizon,version));
create index if not exists forecast_training on forecasts(version,asset,horizon,band,start);
create index if not exists forecast_due on forecasts(start);
create table if not exists outcomes(cid text primary key, winner text check(winner in ('UP','DOWN')),
 observed real, source text);
create table if not exists sales(
 id text primary key references orders,at real not null,sold integer not null check(sold>0),
 basis integer not null check(basis>0),net integer not null check(net>0),
 charge integer not null check(charge>=0),receipt text not null);
create view if not exists portfolio_v3 as
 select p.*,coalesce(s.sold,0) sold,p.qty-coalesce(s.sold,0) remaining,
 p.spent-coalesce(s.basis,0) risk_cost,coalesce(s.net,0) proceeds,
 coalesce(s.charge,0) sale_fee,coalesce(s.net-s.basis,0) sale_pnl,
 s.at sold_at from positions p left join sales s using(id);
create view if not exists realized_v3 as
 select id,at,net-basis pnl,0 stage from sales
 union all
 select id,settled at,pnl-sale_pnl pnl,1 stage from portfolio_v3
 where pnl is not null and remaining>0;
"""

SCHEMA += """
create table if not exists lab_samples(
 cid text,asset text,start integer,horizon integer,version text,at real,x text,prior text,
 data text,primary key(cid,horizon,version));
create index if not exists lab_pairs on lab_samples(asset,start);
create index if not exists lab_train on lab_samples(asset,version,horizon,start);
create table if not exists lab_trials(
 cid text,asset text,horizon integer,side text,band integer,at real,stamp real,cap text,
 observed real,capacity integer,primary key(cid,horizon,side));
create index if not exists lab_pending on lab_trials(observed,at);
create index if not exists lab_liquidity on lab_trials(asset,side,band,observed);
create table if not exists lab_orders(
 cid text, strategy text, asset text,start integer,side text,token text,at real,
 epoch integer,cap text,budget integer,minimum text,tick text,stamp real,rate text,
 state text,reason text,qty integer default 0,spent integer default 0,fees integer default 0,
 filled real,receipt text,exit_plan text,sold integer default 0,credit integer default 0,
 sale_fee integer default 0,sale_at real,sale_receipt text,
 primary key(cid,strategy),unique(asset,start,strategy),
 check(budget>=1000000 and spent between 0 and budget and sold between 0 and qty));
create index if not exists lab_state on lab_orders(strategy,state,start);
"""
