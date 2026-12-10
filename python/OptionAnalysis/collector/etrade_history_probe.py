#!/usr/bin/env python3
"""Probe: does E*TRADE's v1 market API return any HISTORICAL option data?

Read-only market-data calls (quote, optionchains, optionexpiredate, plus a few guessed
history/chart paths). No orders, no account endpoints. Uses the access token already in the
macOS Keychain (etrade_client.py). Never prints secrets or tokens.

Usage:  python collector/etrade_history_probe.py [--env prod|sandbox] [--ticker TSLA]
"""
import argparse
import datetime as dt
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import etrade_client as ec  # noqa: E402

CALLS = 0


def get(sess, path, query=None):
    """Signed GET; returns (http_status, parsed_json_or_None, short_text). Never raises on HTTP errors."""
    global CALLS
    CALLS += 1
    time.sleep(0.4)
    url = f"{ec.DATA_HOSTS[sess.env]}/v1/{path}.json"
    r = sess._get(url, query=query, token=sess.token, token_secret=sess.token_secret)
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status_code, data, (r.text or '')[:200].replace('\n', ' ')


def epoch_utc(v):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return ''
    if v <= 0:
        return ''
    if v > 10**11:
        v //= 1000
    return dt.datetime.fromtimestamp(v, dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')


def err_text(data, text):
    if isinstance(data, dict):
        e = data.get('Error')
        if e:
            return f"Error code {e.get('code')}: {str(e.get('message'))[:150]}"
        msgs = None
        for k, v in data.items():
            if isinstance(v, dict) and v.get('Messages'):
                msgs = v.get('Messages')
        if msgs:
            return 'Messages: ' + json.dumps(msgs)[:200]
    if data is None:
        return 'non-JSON: ' + text[:120]
    return ''


def chain_summary(data):
    r = (data or {}).get('OptionChainResponse') or {}
    pairs = r.get('OptionPair') or []
    sel = r.get('SelectedED')
    sel_s = f"{sel.get('year')}-{int(sel.get('month')):02d}-{int(sel.get('day')):02d}" if isinstance(sel, dict) else None
    n_quoted = 0
    for p in pairs:
        for side in ('Call', 'Put'):
            c = p.get(side)
            if c and ((c.get('bid') or 0) > 0 or (c.get('ask') or 0) > 0 or (c.get('lastPrice') or 0) > 0):
                n_quoted += 1
    roots = sorted({(p.get('Call') or p.get('Put') or {}).get('osiKey', '')[:16] for p in pairs})[:4]
    return len(pairs), sel_s, n_quoted, roots


def quote_summary(data):
    out = []
    qr = (data or {}).get('QuoteResponse') or {}
    for qd in qr.get('QuoteData') or []:
        a = qd.get('All') or qd.get('Option') or qd.get('Intraday') or {}
        prod = qd.get('Product') or {}
        out.append({
            'product': f"{prod.get('symbol')}:{prod.get('securityType')}",
            'status': qd.get('quoteStatus'),
            'quote_time': epoch_utc(qd.get('dateTimeUTC')) or qd.get('dateTime'),
            'last': a.get('lastTrade'), 'bid': a.get('bid'), 'ask': a.get('ask'),
            'prevClose': a.get('previousClose'), 'open': a.get('open'), 'high': a.get('high'),
            'low': a.get('low'), 'prevBid': a.get('optionPreviousBidPrice'),
            'prevAsk': a.get('optionPreviousAskPrice'), 'volume': a.get('totalVolume'), 'OI': a.get('openInterest'),
            'expirationDate': epoch_utc(a.get('expirationDate')) or a.get('expirationDate'),
            'section': [k for k in qd.keys() if k not in ('dateTime', 'dateTimeUTC', 'quoteStatus', 'ahFlag',
                                                         'hasMiniOptions', 'Product')],
        })
    return out, qr.get('Messages')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--env', choices=['prod', 'sandbox'], default='prod')
    ap.add_argument('--ticker', default='TSLA')
    a = ap.parse_args()
    tk = a.ticker.upper()

    sess = ec.OAuthSession(a.env)
    try:
        sess.use_stored_token()          # no renew call: keep the call count to the probe itself
    except ec.NeedsAuthorization as e:
        print(f"NEEDS AUTHORIZATION: {e}")
        return 3
    print(f"=== E*TRADE history probe ({a.env}, {tk}) at {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} local ===")

    # 0. Listed expirations (are past expirations even listed?)
    st, d, tx = get(sess, 'market/optionexpiredate', {'symbol': tk, 'expiryType': 'ALL'})
    exps = (d or {}).get('OptionExpireDateResponse', {}).get('ExpirationDate') or []
    exp_s = [f"{e['year']}-{int(e['month']):02d}-{int(e['day']):02d}" for e in exps]
    print(f"\n[0] optionexpiredate ALL: HTTP {st}; {len(exp_s)} expirations listed; earliest: {min(exp_s) if exp_s else None}; "
          f"first: {exp_s[:5]} {err_text(d, tx)}")

    # 1. optionchains with past expiries and a current control
    print("\n[1] optionchains for past expiries")
    for (y, m, dd, label) in [(2026, 12, 4, 'past weekly'), (2026, 11, 20, 'past monthly'),
                              (2026, 6, 18, 'past, 6 months ago'), (2026, 12, 11, 'control: current weekly'),
                              (2026, 12, 18, 'control: current next weekly')]:
        st, d, tx = get(sess, 'market/optionchains', {
            'symbol': tk, 'expiryYear': y, 'expiryMonth': m, 'expiryDay': dd,
            'includeWeekly': 'true', 'chainType': 'CALLPUT', 'priceType': 'ALL', 'skipAdjusted': 'true'})
        if st == 200 and d:
            n, sel, nq, roots = chain_summary(d)
            top = {k: v for k, v in ((d.get('OptionChainResponse') or {}).items()) if k != 'OptionPair'}
            print(f"  {y}-{m:02d}-{dd:02d} ({label}): HTTP {st}; pairs={n}, returned expiration(SelectedED)={sel}, "
                  f"contracts with any price={nq}; chain meta={json.dumps(top)[:200]}")
        else:
            print(f"  {y}-{m:02d}-{dd:02d} ({label}): HTTP {st}; {err_text(d, tx)}")

    # 2. quotes for expired option contracts
    print("\n[2] market/quote for expired option contracts (and a current control)")
    syms = [f"{tk}:2026:12:4:CALL:380", f"{tk}:2026:12:4:PUT:380", f"{tk}:2026:11:20:CALL:400",
            f"{tk}:2026:6:18:CALL:350", f"{tk}:2026:12:11:CALL:380"]
    for s in syms:
        st, d, tx = get(sess, f"market/quote/{s}", {'detailFlag': 'ALL'})
        qs, msgs = quote_summary(d)
        if st == 200 and qs:
            print(f"  {s}: HTTP {st}; " + '; '.join(json.dumps(q) for q in qs) + ("; " + err_text(d, tx) if err_text(d, tx) else ''))
        else:
            print(f"  {s}: HTTP {st}; {err_text(d, tx) or 'empty response'}")
    # option type spelled 'C' (as in OSI) as a variant
    s = f"{tk}:2026:12:4:C:380"
    st, d, tx = get(sess, f"market/quote/{s}", {'detailFlag': 'ALL'})
    qs, _ = quote_summary(d)
    print(f"  {s} (OSI-style 'C'): HTTP {st}; " + ('; '.join(json.dumps(q) for q in qs) if qs else err_text(d, tx) or 'empty'))

    # 3. undocumented history/chart paths and history-like parameters
    print("\n[3] history/chart/time-series paths and parameters")
    tries = [
        ('market/history/' + tk, None),
        ('market/chart/' + tk, None),
        ('market/timeseries/' + tk, None),
        ('market/optionhistory', {'symbol': tk}),
        ('market/optionchains', {'symbol': tk, 'expiryYear': 2026, 'expiryMonth': 12, 'expiryDay': 4,
                                 'includeWeekly': 'true', 'asOfDate': '2026-12-03'}),
        ('market/quote/' + tk, {'detailFlag': 'INTRADAY'}),
    ]
    for path, q in tries:
        st, d, tx = get(sess, path, q)
        keys = list(d.keys()) if isinstance(d, dict) else None
        extra = ''
        if path.startswith('market/quote') and d:
            qs, _ = quote_summary(d)
            extra = '; ' + '; '.join(json.dumps(x) for x in qs)
        if path == 'market/optionchains' and st == 200:
            n, sel, nq, _ = chain_summary(d)
            extra = f"; pairs={n}, SelectedED={sel}"
        print(f"  {path} {q or ''}: HTTP {st}; keys={keys}; {err_text(d, tx)}{extra}")

    # 4. current option quote detailFlag=ALL: previous close / OHLC?
    print("\n[4] detailFlag=ALL fields for a CURRENT option contract and the underlying")
    for s in [f"{tk}:2026:12:11:CALL:380", tk]:
        st, d, tx = get(sess, f"market/quote/{s}", {'detailFlag': 'ALL'})
        qd = ((d or {}).get('QuoteResponse') or {}).get('QuoteData') or [{}]
        a_ = qd[0].get('All') or {}
        print(f"  {s}: HTTP {st}; quoteStatus={qd[0].get('quoteStatus')}; quote time={epoch_utc(qd[0].get('dateTimeUTC'))}")
        fields = ['lastTrade', 'bid', 'ask', 'previousClose', 'open', 'high', 'low', 'changeClose',
                  'totalVolume', 'previousDayVolume', 'openInterest', 'timeOfLastTrade']
        print('     ' + ', '.join(f"{k}={a_.get(k)}" for k in fields))
        print('     all field names: ' + ', '.join(sorted(a_.keys())))

    print(f"\nTotal E*TRADE API calls in this probe: {CALLS}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
