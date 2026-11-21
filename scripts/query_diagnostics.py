"""Lossless DuckDB profiles plus OS process telemetry for benchmark statements."""
import ctypes
import ctypes.util
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import resource
import sys
import threading
import time


def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+f'.{os.getpid()}.part')
    temporary.write_text(json.dumps(value,indent=2,default=str)+'\n');temporary.replace(path)


def table(con,sql,parameters=None):
    result=con.execute(sql,parameters or [])
    # DuckDB's Python TIMESTAMPTZ conversion otherwise requires optional pytz.
    # Metadata timestamps retain their full SQL representation as strings.
    zoned=[c[0] for c in result.description if 'WITH TIME ZONE' in str(c[1])]
    if zoned:
        names=['"'+name.replace('"','""')+'"' for name in zoned]
        casts=','.join(f'{name}::VARCHAR AS {name}' for name in names)
        result=con.execute('SELECT * REPLACE ('+casts+') FROM ('+sql+') diagnostics',parameters or [])
    names=[c[0] for c in result.description]
    return [dict(zip(names,row)) for row in result.fetchall()]


def literal(value):return "'"+str(value).replace("'","''")+"'"


class DarwinUsage(ctypes.Structure):
    # macOS SDK sys/resource.h: rusage_info_v2, passed to proc_pid_rusage(pid,2,...).
    _fields_=[('uuid',ctypes.c_uint8*16)]+[(name,ctypes.c_uint64) for name in (
        'user_time','system_time','pkg_idle_wkups','interrupt_wkups','pageins',
        'wired_size','resident_size','phys_footprint','proc_start_abstime',
        'proc_exit_abstime','child_user_time','child_system_time','child_pkg_idle_wkups',
        'child_interrupt_wkups','child_pageins','child_elapsed_abstime',
        'diskio_bytesread','diskio_byteswritten')]


_libproc=None
def process_sample():
    global _libproc
    usage=resource.getrusage(resource.RUSAGE_SELF)
    result={'monotonic':time.monotonic(),'cpu_user_seconds':usage.ru_utime,
            'cpu_system_seconds':usage.ru_stime,
            'process_peak_rss_bytes':usage.ru_maxrss*(1 if sys.platform=='darwin' else 1024),
            'minor_faults':usage.ru_minflt,'major_faults':usage.ru_majflt,
            'voluntary_context_switches':usage.ru_nvcsw,'involuntary_context_switches':usage.ru_nivcsw}
    try:
        if sys.platform=='darwin':
            if _libproc is None:
                _libproc=ctypes.CDLL(ctypes.util.find_library('proc'),use_errno=True)
                _libproc.proc_pid_rusage.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_void_p]
                _libproc.proc_pid_rusage.restype=ctypes.c_int
            info=DarwinUsage()
            if _libproc.proc_pid_rusage(os.getpid(),2,ctypes.byref(info))!=0:
                raise OSError(ctypes.get_errno(),'proc_pid_rusage failed')
            result.update(rss_bytes=info.resident_size,physical_footprint_bytes=info.phys_footprint,
                          disk_read_bytes=info.diskio_bytesread,disk_write_bytes=info.diskio_byteswritten,
                          disk_io_source='macOS proc_pid_rusage RUSAGE_INFO_V2')
        elif sys.platform.startswith('linux'):
            statm=Path('/proc/self/statm').read_text().split()
            io=dict(line.split(':',1) for line in Path('/proc/self/io').read_text().splitlines())
            result.update(rss_bytes=int(statm[1])*os.sysconf('SC_PAGE_SIZE'),
                          disk_read_bytes=int(io['read_bytes']),disk_write_bytes=int(io['write_bytes']),
                          disk_io_source='Linux /proc/self/io storage counters')
        else:result['telemetry_error']='RSS and storage counters unsupported on '+sys.platform
    except Exception as error:result['telemetry_error']=str(error)
    return result


class Telemetry:
    def __init__(self,path,interval=.25):
        self.output=Path(path).open('w');self.interval=interval;self.done=threading.Event()
        self.first=process_sample();self.last=self.first;self.peak=self.first.get('rss_bytes')
        self.output.write(json.dumps(self.first)+'\n');self.output.flush()
        self.thread=threading.Thread(target=self.loop,daemon=True);self.thread.start()

    def sample(self):
        current=process_sample();elapsed=current['monotonic']-self.last['monotonic']
        cpu=sum(current[k]-self.last[k] for k in ('cpu_user_seconds','cpu_system_seconds'))
        current['cpu_utilization_percent']=100*cpu/elapsed if elapsed else 0
        current['cpu_utilization_machine_percent']=current['cpu_utilization_percent']/(os.cpu_count() or 1)
        self.last=current
        if 'rss_bytes' in current:self.peak=max(self.peak or 0,current['rss_bytes'])
        self.output.write(json.dumps(current)+'\n');self.output.flush()

    def loop(self):
        while not self.done.wait(self.interval):self.sample()

    def finish(self):
        self.done.set();self.thread.join();self.sample();self.output.close()
        elapsed=self.last['monotonic']-self.first['monotonic']
        result={'wall_seconds':elapsed,'peak_rss_bytes':self.peak,
                'process_peak_rss_bytes':self.last['process_peak_rss_bytes'],
                'sampling_interval_seconds':self.interval,'disk_io_source':self.last.get('disk_io_source'),
                'telemetry_error':self.last.get('telemetry_error')}
        for key in ('cpu_user_seconds','cpu_system_seconds','disk_read_bytes','disk_write_bytes',
                    'minor_faults','major_faults','voluntary_context_switches','involuntary_context_switches'):
            result[key]=self.last[key]-self.first[key] if key in self.last and key in self.first else None
        result['cpu_utilization_percent']=100*(result['cpu_user_seconds']+result['cpu_system_seconds'])/elapsed if elapsed else 0
        result['cpu_utilization_machine_percent']=result['cpu_utilization_percent']/(os.cpu_count() or 1)
        return result


class Diagnostics:
    def __init__(self,path,task):
        self.path=Path(path).resolve();self.path.mkdir(parents=True,exist_ok=True)
        self.statements=[];self.sequence=0
        save(self.path/'input.json',{**task,'pid':os.getpid(),'started_utc':datetime.now(timezone.utc).isoformat()})

    def context(self,con,database):
        def capture(sql):
            try:return table(con,sql)
            except Exception as error:return {'unavailable':str(error)}
        context={'version':capture('SELECT * FROM pragma_version()'),
                 'settings':capture('SELECT * FROM duckdb_settings()'),
                 'extensions':capture('SELECT * FROM duckdb_extensions()'),
                 'database_size':capture('SELECT * FROM pragma_database_size()')}
        save(self.path/'context.json',context)
        # Shared native structural metadata is written once, not duplicated for
        # thousands of queries. Fixture schemas are unique and remain per case.
        import hashlib
        key=hashlib.sha256(str(database).encode()).hexdigest()[:20]
        target=self.path/'database.json' if database==':memory:' else self.path.parent.parent/'databases'/f'{key}.json'
        if not target.exists():
            schema={name:capture(f'SELECT * FROM {name}()') for name in
                    ('duckdb_databases','duckdb_schemas','duckdb_tables','duckdb_views','duckdb_columns','duckdb_indexes','duckdb_constraints')}
            storage={}
            for row in schema.get('duckdb_tables',[]) if isinstance(schema.get('duckdb_tables'),list) else []:
                if row.get('internal'):continue
                qualified='"'+row['schema_name'].replace('"','""')+'"."'+row['table_name'].replace('"','""')+'"'
                storage[qualified]=capture('SELECT * FROM pragma_storage_info('+literal(qualified)+')')
            save(target,{'database':database,'catalog':schema,'storage_info':storage})
        save(self.path/'database_reference.json',{'path':str(target)})
        save(self.path/'profiling_settings.json',capture("SELECT * FROM duckdb_settings() WHERE name LIKE '%profil%' OR name LIKE '%log%' OR name='errors_as_json'"))

    def configure(self,con):
        # Setting detailed mode can enable the profiler in this DuckDB version.
        # Route bootstrap output to a file and disable it before metadata SQL.
        con.execute('SET profiling_output='+literal(self.path/'profiling-bootstrap.json'))
        con.execute("SET enable_profiling='json'")
        con.execute("SET profiling_mode='detailed'")
        con.execute("SET profiling_coverage='ALL'")
        con.execute('PRAGMA disable_profiling')
        con.execute("SET explain_output='all'")
        con.execute('SET errors_as_json=true')
        try:
            con.execute("SET logging_level='debug'")
            con.execute('SET enable_logging=true')
        except Exception as error:save(self.path/'logging_configuration_error.json',{'error':str(error)})

    def before(self,con,statement,phase):
        self.sequence+=1;directory=self.path/f'{self.sequence:04d}-{phase}';directory.mkdir()
        data={'statement_index':self.sequence,'phase':phase,'sql':statement.query,
              'statement_type':str(statement.type),'status':'running','plans':None}
        (directory/'query.sql').write_text(statement.query)
        save(directory/'statement.json',data)
        save(self.path/'state.json',{'phase':phase,'statement_index':self.sequence,'status':'running'})
        if str(statement.type) in ('StatementType.SELECT','StatementType.EXPLAIN'):
            try:data['plans']=table(con,'EXPLAIN (FORMAT JSON) '+statement.query)
            except Exception as error:data['plan_error']=str(error)
        save(directory/'statement.json',data)
        profile=directory/'profile.json'
        con.execute('SET profiling_output='+literal(profile))
        con.execute("SET enable_profiling='json'")
        return directory,data,Telemetry(directory/'resources.jsonl')

    def after(self,con,handle,status,rows,error=None):
        directory,data,sampler=handle;data['os_metrics']=sampler.finish()
        data.update(status=status,rows_returned=rows,error=error)
        if error:
            try:data['error_json']=json.loads(error)
            except (ValueError,TypeError):pass
        if status=='ok' and con.description:data['result_schema']=[[str(v) if v is not None else None for v in column] for column in con.description]
        try:con.execute('PRAGMA disable_profiling')
        except Exception as disable_error:data['profiling_error']=str(disable_error)
        profile=directory/'profile.json';data['profile_status']='available' if profile.exists() else 'not_emitted'
        if profile.exists():
            try:data['duckdb_metrics']=json.loads(profile.read_text())
            except ValueError:data['profile_status']='invalid_json'
        save(directory/'statement.json',data);self.statements.append(data)
        save(self.path/'state.json',{'phase':data['phase'],'statement_index':data['statement_index'],'status':status})

    def finish(self,con):
        try:
            con.execute('SET enable_logging=false')
            save(self.path/'logs.json',table(con,'SELECT * FROM duckdb_logs()'))
            save(self.path/'context_after.json',{'settings':table(con,'SELECT * FROM duckdb_settings()'),
                 'database_size':table(con,'SELECT * FROM pragma_database_size()')})
        except Exception as error:save(self.path/'final_context_error.json',{'error':str(error)})
        return self.aggregate(self.statements,self.path)

    @staticmethod
    def aggregate(statements,path):
        query=[s for s in statements if s['phase']=='query' and 'os_metrics' in s and s.get('execution_started',True)]
        result={'metrics_partial':False}
        for key in ('cpu_user_seconds','cpu_system_seconds','disk_read_bytes','disk_write_bytes'):
            values=[s['os_metrics'].get(key) for s in query]
            result[key]=sum(values) if values and all(v is not None for v in values) else None
        result['execution_ms']=sum(s['os_metrics']['wall_seconds'] for s in query)*1000 if query else None
        peaks=[s['os_metrics'].get('peak_rss_bytes') for s in query if s['os_metrics'].get('peak_rss_bytes') is not None]
        result['peak_rss_bytes']=max(peaks) if peaks else None
        if result['execution_ms']:
            result['cpu_utilization_percent']=100000*(result['cpu_user_seconds']+result['cpu_system_seconds'])/result['execution_ms']
            result['cpu_utilization_machine_percent']=result['cpu_utilization_percent']/(os.cpu_count() or 1)
        for output,key,operation in [('duckdb_peak_buffer_memory_bytes','system_peak_buffer_memory',max),
             ('duckdb_peak_temp_dir_bytes','system_peak_temp_dir_size',max),('duckdb_cpu_time_seconds','cpu_time',sum),
             ('duckdb_latency_seconds','latency',sum),('duckdb_bytes_read','total_bytes_read',sum),('duckdb_bytes_written','total_bytes_written',sum)]:
            values=[s['duckdb_metrics'][key] for s in query if key in s.get('duckdb_metrics',{})]
            result[output]=operation(values) if values else None
        result['diagnostics_path']=str(path)
        result['profiles_available']=sum(s['profile_status']=='available' for s in query)
        result['profiles_expected']=len(query)
        save(Path(path)/'metrics.json',result)
        return result


def recover_diagnostics(path):
    """Recover last observed telemetry after a parent-enforced deadline/crash."""
    path=Path(path);statements=[]
    for file in sorted(path.glob('*/statement.json')):
        data=json.loads(file.read_text())
        if 'os_metrics' not in data:
            samples=file.parent/'resources.jsonl'
            if samples.exists():
                records=[]
                for line in samples.read_text().splitlines():
                    try:records.append(json.loads(line))
                    except ValueError:pass # A killed worker may leave a partial final line.
                if records:
                    first,last=records[0],records[-1]
                    metrics={'wall_seconds':last['monotonic']-first['monotonic'],
                             'peak_rss_bytes':max((r.get('rss_bytes',0) for r in records),default=None),
                             'disk_io_source':last.get('disk_io_source'),'partial':True}
                    for key in ('cpu_user_seconds','cpu_system_seconds','disk_read_bytes','disk_write_bytes'):
                        metrics[key]=last[key]-first[key] if key in first and key in last else None
                    data['os_metrics']=metrics
            data.update(status='worker_stopped',profile_status='not_emitted',metrics_partial=True)
            save(file,data)
        statements.append(data)
    metrics=Diagnostics.aggregate(statements,path);metrics['metrics_partial']=True
    save(path/'metrics.json',metrics)
    return metrics
