"""Exact output comparisons on one prepared database; no query repair or filtering."""
from datetime import date,datetime,time as datetime_time,timedelta,timezone
from decimal import Decimal
import json
import math
from pathlib import Path
import sqlite3
import struct
import threading
import time
from uuid import UUID


def encode(value):
    """Canonical, length-delimited values, without lossy hashes or float rounding."""
    def framed(tag,data):return tag+struct.pack('>Q',len(data))+data
    if value is None:return b'N'
    if isinstance(value,bool):return b'T' if value else b'F'
    if isinstance(value,int):return framed(b'I',str(value).encode())
    if isinstance(value,float):
        if math.isnan(value):return b'Q'
        return b'D'+struct.pack('>d',0.0 if value==0 else value)
    if isinstance(value,str):return framed(b'S',value.encode('utf-8'))
    if isinstance(value,bytes):return framed(b'B',value)
    if isinstance(value,Decimal):
        sign,digits,exponent=value.as_tuple();digits=list(digits)
        if isinstance(exponent,int):
            while len(digits)>1 and digits[-1]==0:digits.pop();exponent+=1
            if not any(digits):sign=0;exponent=0
        return framed(b'E',encode((sign,tuple(digits),exponent)))
    if isinstance(value,datetime):
        if value.tzinfo is not None:value=value.astimezone(timezone.utc)
        return framed(b'Z',value.isoformat().encode())
    if isinstance(value,date):return framed(b'A',value.isoformat().encode())
    if isinstance(value,datetime_time):return framed(b'H',value.isoformat().encode())
    if isinstance(value,timedelta):return framed(b'V',encode((value.days,value.seconds,value.microseconds)))
    if isinstance(value,UUID):return b'U'+value.bytes
    if isinstance(value,(tuple,list)):
        return framed(b'L',b''.join(framed(b'e',encode(v)) for v in value))
    if isinstance(value,dict):
        pairs=sorted((encode(k),encode(v)) for k,v in value.items())
        return framed(b'M',b''.join(framed(b'k',k)+framed(b'v',v) for k,v in pairs))
    raise TypeError('Unsupported result value type: '+type(value).__name__)


def ordered_statement(con,statement):
    parsed=json.loads(con.execute('SELECT json_serialize_sql(?)',[statement.query]).fetchone()[0])
    if parsed.get('error'):raise ValueError('Cannot determine outer result ordering: '+str(parsed))
    node=parsed['statements'][0]['node']
    return any(modifier['type']=='ORDER_MODIFIER' for modifier in node.get('modifiers',[]))


class ExecutionBudget:
    def __init__(self,con,limit_ms=None,clock=None):
        self.con=con;self.limit_ms=limit_ms;self.clock=clock;self.used=0.0;self.expired=threading.Event()

    def call(self,function,*args):
        remaining=None if self.limit_ms is None else self.limit_ms/1000-self.used
        if remaining is not None and remaining<=0:raise TimeoutError('Rewrite execution budget exceeded')
        def interrupt():self.expired.set();self.con.interrupt()
        timer=None;start=time.monotonic()
        if self.clock is not None:
            with self.clock.get_lock():self.clock[:]=[start,self.used]
        try:
            if remaining is not None:
                timer=threading.Timer(remaining,interrupt);timer.daemon=True;timer.start()
            return function(*args)
        finally:
            self.used+=time.monotonic()-start
            if self.clock is not None:
                with self.clock.get_lock():self.clock[:]=[0,self.used]
            if timer is not None:timer.cancel();timer.join()
            if self.expired.is_set():raise TimeoutError('Rewrite execution budget exceeded')


def compare_results(con,original,rewritten,workspace,execution_limit_ms=None,execution_clock=None):
    result={'status':'ok','equivalence_status':'not_verified','equivalence_reason':'',
            'equivalence_scope':'loaded_test_data','equivalence_method':'exact_rows_sqlite_multiset_and_order',
            'comparison_statements':[]}
    storage=Path(workspace)/'result-comparison.sqlite'
    disk=None
    try:
        left=con.extract_statements(original);right=con.extract_statements(rewritten)
        if len(left)!=len(right):return {**result,'equivalence_status':'different','equivalence_reason':'Statement counts differ'}
        if any(str(s.type)!='StatementType.SELECT' for s in [*left,*right]):
            return {**result,'equivalence_reason':'Only SELECT result sets can be compared'}
        disk=sqlite3.connect(storage)
        disk.execute('CREATE TABLE bag (row BLOB PRIMARY KEY, n INTEGER NOT NULL) WITHOUT ROWID')
        disk.execute('CREATE TABLE ordered (position INTEGER PRIMARY KEY, row BLOB NOT NULL)')
        rewrite_clock=ExecutionBudget(con,execution_limit_ms,execution_clock)
        for number,(source,candidate) in enumerate(zip(left,right),1):
            ordered=ordered_statement(con,source)
            disk.execute('DELETE FROM bag');disk.execute('DELETE FROM ordered')
            counts=[];order_matches=True;schema=None
            for side,statement in enumerate((source,candidate)):
                clock=rewrite_clock if side else ExecutionBudget(con)
                clock.call(con.execute,statement)
                columns=[(column[0],str(column[1])) for column in con.description]
                if any(any(t in typ.upper() for t in ('UNION(','TIMESTAMP_NS','TIME_NS','VARIANT')) or typ.upper()=='BIT' for _,typ in columns):
                    raise TypeError('Result type has no complete canonical Python representation')
                if side==0:schema=columns
                elif columns!=schema:
                    return {**result,'equivalence_status':'different','equivalence_reason':f'Statement {number}: output column names or types differ'}
                count=0
                while batch:=clock.call(con.fetchmany,10000):
                    if side == 1 and count + len(batch) > counts[0]:
                        return {**result, 'equivalence_status': 'different',
                                'equivalence_reason': f'Statement {number}: rewrite returns more rows than original'}
                    encoded=[encode(tuple(row)) for row in batch]
                    sign=1 if side==0 else -1
                    disk.executemany('INSERT INTO bag VALUES (?,?) ON CONFLICT(row) DO UPDATE SET n=n+excluded.n',
                                     ((row,sign) for row in encoded))
                    if ordered:
                        if side==0:disk.executemany('INSERT INTO ordered VALUES (?,?)',enumerate(encoded,start=count))
                        else:
                            expected=[row[0] for row in disk.execute('SELECT row FROM ordered WHERE position>=? AND position<? ORDER BY position',(count,count+len(encoded)))]
                            if expected!=encoded:order_matches=False
                    count+=len(encoded)
                    disk.commit()
                counts.append(count)
            record={'statement_index':number,'original_rows':counts[0],'rewritten_rows':counts[1],
                    'ordered':ordered,'order_matches':order_matches,'columns':schema}
            result['comparison_statements'].append(record)
            if counts[0]!=counts[1] or disk.execute('SELECT 1 FROM bag WHERE n!=0 LIMIT 1').fetchone():
                return {**result,'equivalence_status':'different','equivalence_reason':f'Statement {number}: row values or duplicate counts differ'}
            if ordered and not order_matches:
                # ORDER BY ties can legally permute rows: do not claim a semantic mismatch.
                return {**result,'equivalence_reason':f'Statement {number}: row order differs; ORDER BY ties require analysis'}
        return {**result,'equivalence_status':'equivalent','equivalence_reason':'All result sets match on loaded test data'}
    except Exception as error:
        return {**result,'equivalence_reason':str(error),
                'execution_timed_out':isinstance(error,TimeoutError)}
    finally:
        if disk is not None:disk.close()
        storage.unlink(missing_ok=True)
