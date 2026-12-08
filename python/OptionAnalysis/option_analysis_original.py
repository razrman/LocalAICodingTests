import requests
import json
import datetime
import sys

ticker = "TSLA"
itmleap = .8
weeklyotm = 1.04
leapyear = 2028
leapmonth = 1
contracts = 5

s = requests.Session()
s.headers.update({'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'})

#print("Fetching cookie and crumb...")
s.get('https://fc.yahoo.com')
crumb = s.get('https://query2.finance.yahoo.com/v1/test/getcrumb').text
#print(f"Crumb fetched: {crumb[:10]}...\n")

base_url = 'https://query2.finance.yahoo.com/v7/finance/options/' + ticker

print("Fetching base option chain...")
base = s.get(base_url, params={'crumb': crumb}).json()['optionChain']['result'][0]

spot = base['quote']['regularMarketPrice']
print(f"{ticker} spot fetched: ${spot:.2f}\n")

exp_dates = base['expirationDates']
for d in exp_dates:
  print(datetime.datetime.fromtimestamp(d).strftime('%b-%d-%Y '), end="")
print()

if len(exp_dates) > 0:
  print(f"Found {len(exp_dates)} expiration dates.\n")
else:
  print(f"Option chain not on Yahoo.\n")
  sys.exit(0)

print(f"Selecting and fetching {leapyear} month {leapmonth} LEAP (ITM {itmleap} call)")
leap_unix = next((u for u in exp_dates if datetime.datetime(leapyear,leapmonth,1).timestamp() < u < datetime.datetime(leapyear,leapmonth+1,1).timestamp()), max(exp_dates))
leap = s.get(base_url, params={'date': leap_unix, 'crumb': crumb}).json()['optionChain']['result'][0]
leap_dt = datetime.datetime.fromtimestamp(leap_unix).strftime('%b %Y')

calls = leap['options'][0]['calls']
leap_call = min([c for c in calls if c['inTheMoney']], key=lambda c: abs(c['strike'] - spot*itmleap), default=calls[0])
leap_mid = (leap_call['bid'] + leap_call['ask']) / 2 if leap_call['bid'] and leap_call['ask'] else leap_call.get('lastPrice', 0)

cost = leap_mid * 100 * contracts

print(f"Calculate for {contracts} contracts.")
print(f"LEAP selected: {leap_dt} ${leap_call['strike']} call")
print(f"  Bid/Ask: ${leap_call.get('bid',0):.2f}/${leap_call.get('ask',0):.2f} → Mid ${leap_mid:.2f}")
print(f"  Total cost: ${cost:,.0f}\n")

current = datetime.datetime.now().timestamp()
jan_unix = sorted([u for u in exp_dates if u > current])[:5]

total_income = 0
print(f"Fetching weekly short legs ({weeklyotm} OTM calls):")
for i, u in enumerate(jan_unix[:5], 1):
    print(f"  Fetching chain for expiration {datetime.datetime.fromtimestamp(u).strftime('%b %d, %Y')}...")
    chain = s.get(base_url, params={'date': u, 'crumb': crumb}).json()['optionChain']['result'][0]
    # print(f"chain: {i}, {u}")
    exp_dt = datetime.datetime.fromtimestamp(u).strftime('%b %d, %Y')
    thu_dt = (datetime.datetime.fromtimestamp(u) - datetime.timedelta(days=1)).strftime('%b %d, %Y')

    calls = chain['options'][0]['calls']
    short_call = min([c for c in calls if not c['inTheMoney']], key=lambda c: abs(c['strike'] - spot*weeklyotm), default=calls[-1])
    mid = (short_call['bid'] + short_call['ask']) / 2 if short_call['bid'] and short_call['ask'] else short_call.get('lastPrice', 0)
    credit = mid * 100 * contracts
    total_income += credit

    print(f"  Week {i}: {exp_dt} ${short_call['strike']} call @ ${mid:.2f} (credit ${credit:,.0f})")
    print(f"    Sell on: {thu_dt}")

print(f"\nTotal estimated income: ${total_income:,.0f}")
print(f"Estimated return on LEAP cost: {total_income / cost * 100:.1f}% (if all expire worthless)")
