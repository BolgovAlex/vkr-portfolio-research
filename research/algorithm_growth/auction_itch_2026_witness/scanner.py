"""Read accepted WMT extractor records, retaining H only for frozen tickers and two diagnostics."""
from collections import Counter
import subprocess


def symbol(raw):
    data=bytes.fromhex(raw)
    if len(data)!=8:
        raise ValueError('invalid stock symbol width')
    return data.decode('ascii').rstrip(' ')


def read_events(executable, source, tickers):
    proc=subprocess.Popen([str(executable),str(source)],stdout=subprocess.PIPE,text=True)
    events=[]; meta=None; seen=Counter(); last_sequence=0
    try:
        for line in proc.stdout:
            data=line.rstrip('\n').split(','); kind=data[0]
            if meta is not None:
                raise ValueError('output after terminal metadata')
            if kind=='M':
                if len(data)!=8:
                    raise ValueError('invalid metadata')
                records,uncompressed,qall,qclose,ball,starts,ends=map(int,data[1:])
                meta={'records':records,'uncompressed_bytes':uncompressed,'Q_all':qall,'Q_closing_C':qclose,
                      'B_all':ball,'system_start_O':starts,'system_end_C':ends}
                continue
            if kind not in ('R','H','Q','B') or (len(data)!=(8 if kind=='Q' else 3 if kind=='B' else 7)):
                raise ValueError('unexpected scanner record')
            seq=int(data[1])
            if seq<=last_sequence:
                raise ValueError('nonmonotone event sequence')
            last_sequence=seq; seen[kind]+=1
            if kind=='B':
                events.append({'type':kind,'sequence':seq,'match_id':int(data[2])})
                continue
            loc,ts,name=int(data[2]),int(data[3]),symbol(data[4])
            if not 0<=ts<86400*10**9:
                raise ValueError('timestamp outside session day')
            if kind=='R':
                events.append({'type':kind,'sequence':seq,'locate':loc,'time_ns':ts,'symbol':name,
                               'category':chr(int(data[5])),'authenticity':chr(int(data[6]))})
            elif kind=='H':
                if name in tickers:
                    reason=bytes.fromhex(data[6])
                    if len(reason)!=4:
                        raise ValueError('invalid H reason width')
                    events.append({'type':kind,'sequence':seq,'locate':loc,'time_ns':ts,'symbol':name,
                                   'state':chr(int(data[5])),'reason':reason.decode('ascii').rstrip(' ')})
            else:
                events.append({'type':kind,'sequence':seq,'locate':loc,'time_ns':ts,'symbol':name,
                               'shares':int(data[5]),'price_raw_1e4':int(data[6]),'match_id':int(data[7])})
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        raise
    finally:
        proc.stdout.close()
    code=proc.wait()
    if code or meta is None:
        raise ValueError('full tape reader failed or missing EOF metadata')
    if (meta['Q_closing_C'],meta['B_all'],meta['system_start_O'],meta['system_end_C']) != (seen['Q'],seen['B'],1,1):
        raise ValueError('reader output counters mismatch')
    if last_sequence>meta['records']:
        raise ValueError('event sequence exceeds record count')
    meta['directory_messages']=seen['R']
    meta['trading_action_messages']=seen['H']
    meta['retained_trading_actions']=sum(e['type']=='H' for e in events)
    return events,meta
