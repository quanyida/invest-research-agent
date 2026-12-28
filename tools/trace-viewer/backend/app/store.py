"""SQLite persistence. Bounded, indexed reads and serialized aggregate updates."""
from __future__ import annotations

import math
import secrets
import time
from collections import defaultdict
from datetime import datetime,timezone

from sqlalchemy import (BigInteger, Column, Computed, ForeignKey, Index, Integer, JSON, MetaData,
                        String, Table, case, create_engine, delete, event, func, select, text, update)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import URL

metadata=MetaData()
app_meta=Table("viewer_meta",metadata,Column("key",String,primary_key=True),Column("value",String,nullable=False))
traces=Table("traces",metadata,
    Column("trace_id",String(32),primary_key=True),Column("root_span_id",String(16)),
    Column("service_name",String(96)),Column("conversation_id",String(36)),Column("message_id",String(36)),
    Column("run_id",String(36)),Column("user_id",String(20)),Column("question_label",String(24)),
    Column("root_span_name",String(200)),Column("start_ns",BigInteger,nullable=False),Column("end_ns",BigInteger,nullable=False),
    Column("duration_ns",BigInteger,Computed("end_ns - start_ns")),Column("status",String(8),nullable=False),
    Column("span_count",Integer,nullable=False),Column("created_ns",BigInteger,nullable=False))
spans=Table("spans",metadata,
    Column("trace_id",String(32),ForeignKey("traces.trace_id",ondelete="CASCADE"),primary_key=True),
    Column("span_id",String(16),primary_key=True),Column("parent_span_id",String(16)),Column("span_name",String(200),nullable=False),
    Column("span_kind",String(16),nullable=False),Column("span_type",String(16),nullable=False),
    Column("start_ns",BigInteger,nullable=False),Column("end_ns",BigInteger,nullable=False),
    Column("status",String(8),nullable=False),Column("attributes",JSON,nullable=False),Column("events",JSON,nullable=False),
    Column("resource",JSON,nullable=False),Column("scope",JSON,nullable=False))
for key in ("start_ns","end_ns","run_id","conversation_id","message_id","service_name","status","duration_ns"):
    Index("traces_"+key+"_idx",traces.c[key])
Index("spans_trace_order_idx",spans.c.trace_id,spans.c.start_ns,spans.c.span_id)

def iso(ns):
    seconds,sub=divmod(ns,10**9)
    return datetime.fromtimestamp(seconds,tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")+f".{sub:09d}Z"

def present(row):
    d=dict(row)
    start,end=d.pop("start_ns"),d.pop("end_ns")
    d.pop("duration_ns",None)
    d.update(start_time=iso(start),end_time=iso(end),duration_ms=(end-start)/10**6)
    if "created_ns" in d:
        d["created_at"]=iso(d.pop("created_ns"))
        d["question_summary"]=d["question_label"]
    if "events" in d:
        d["events"]=[{**{k:v for k,v in e.items() if k!="time_ns"},"time":iso(e["time_ns"])} for e in d["events"]]
    return d


class TraceStore:
    def __init__(self,config):
        self.config=config
        config.db.parent.mkdir(parents=True,exist_ok=True)
        self.engine=create_engine(URL.create("sqlite",database=str(config.db)),
                                  connect_args={"check_same_thread":False,"timeout":5.0})
        @event.listens_for(self.engine,"connect")
        def sqlite_settings(connection,_):
            query=connection.cursor()
            try:
                query.execute("PRAGMA journal_mode=WAL")
                query.execute("PRAGMA synchronous=NORMAL")
                query.execute("PRAGMA foreign_keys=ON")
                query.execute("PRAGMA busy_timeout=5000")
            finally:
                query.close()
        metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.execute(insert(app_meta).values(key="user_hash_salt",value=secrets.token_hex(32)).on_conflict_do_nothing())
            self.user_hash_salt=bytes.fromhex(conn.scalar(select(app_meta.c.value).where(app_meta.c.key=="user_hash_salt")))
    def close(self):
        self.engine.dispose()
    def check(self):
        with self.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    def ingest(self,rows):
        if not rows:
            return 0
        groups=defaultdict(list)
        for row in rows:
            groups[row["trace_id"]].append(row)
        rejected=0
        now=time.time_ns()
        with self.engine.begin() as conn:
            # Cap counts and derive the trace summary in the same write lock, regardless
            # of simultaneous exporter retries or a periodic retention transaction.
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            for trace_id, incoming in groups.items():
                old=conn.execute(select(traces).where(traces.c.trace_id==trace_id)).mappings().first()
                # Never associate differing runs with a single trace, even from an
                # erroneous sender. Ambiguous initial submissions are refused.
                run_ids={v for row in incoming if (v:=row["attributes"].get("invest.run_id"))}
                if old and old["run_id"]:
                    anchor=old["run_id"]
                elif len(run_ids)==1:
                    anchor=next(iter(run_ids))
                elif len(run_ids)>1:
                    rejected+=len(incoming)
                    continue
                else:
                    anchor=None
                accepted=[row for row in incoming if row["attributes"].get("invest.run_id") in (None,anchor)]
                rejected+=len(incoming)-len(accepted)
                if not accepted:
                    continue
                existing=set(conn.scalars(select(spans.c.span_id).where(spans.c.trace_id==trace_id)))
                to_insert=[]
                for row in accepted:
                    if row["span_id"] not in existing:
                        if len(existing)>=self.config.max_stored_spans_per_trace:
                            rejected+=1
                            continue
                        existing.add(row["span_id"])
                    to_insert.append(row)
                if not to_insert:
                    continue
                if not old:
                    conn.execute(insert(traces).values(trace_id=trace_id,start_ns=to_insert[0]["start_ns"],
                        end_ns=to_insert[0]["end_ns"],span_count=0,status="unset",created_ns=now,run_id=anchor))
                stmt=insert(spans)
                conn.execute(stmt.on_conflict_do_update(
                    index_elements=["trace_id","span_id"],
                    set_={k:stmt.excluded[k] for k in spans.c.keys() if k not in ("trace_id","span_id")},
                    where=stmt.excluded.end_ns>spans.c.end_ns,
                ),to_insert)
                where=spans.c.trace_id==trace_id
                summary=conn.execute(select(func.min(spans.c.start_ns),func.max(spans.c.end_ns),func.count(),
                    func.max(case((spans.c.status=="error",2),(spans.c.status=="ok",1),else_=0))).where(where)).one()
                root=conn.execute(select(spans).where(where,spans.c.parent_span_id.is_(None))
                    .order_by(case((spans.c.span_type=="agent",0),else_=1),spans.c.start_ns,spans.c.span_id).limit(1)).mappings().first()
                first=root or conn.execute(select(spans).where(where).order_by(spans.c.start_ns,spans.c.span_id).limit(1)).mappings().one()
                flags=first["attributes"]
                info={k:flags.get("invest."+k) or (old[k] if old else None)
                      for k in ("conversation_id","message_id","run_id","user_id","question_label")}
                # Root status describes the run; a recovered child tool error should
                # remain visible without changing an explicitly successful root.
                status=root["status"] if root and root["status"]!="unset" else {0:"unset",1:"ok",2:"error"}[summary[3]]
                conn.execute(update(traces).where(traces.c.trace_id==trace_id).values(
                    root_span_id=root["span_id"] if root else None,root_span_name=root["span_name"] if root else None,
                    service_name=first["resource"].get("service.name") or (old["service_name"] if old else None),
                    start_ns=summary[0],end_ns=summary[1],span_count=summary[2],status=status,
                    **(info | {"run_id":anchor}),
                ))
        return rejected
    def list(self,filters,start_ns,end_ns,page,page_size,question_label=None):
        q=[traces.c[key]==v for key,v in filters.items()]
        if start_ns is not None: q.append(traces.c.start_ns>=start_ns)
        if end_ns is not None: q.append(traces.c.start_ns<=end_ns)
        if question_label:
            q.append(func.instr(" / "+traces.c.question_label+" / "," / "+question_label+" / ")>0)
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            total=conn.scalar(select(func.count()).select_from(traces).where(*q))
            rows=conn.execute(select(traces).where(*q).order_by(traces.c.start_ns.desc(),traces.c.trace_id.desc())
                                 .offset((page-1)*page_size).limit(page_size)).mappings().all()
        return dict(items=[present(r) for r in rows],total=total,page=page,page_size=page_size)
    def detail(self,trace_id):
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            root=conn.execute(select(traces).where(traces.c.trace_id==trace_id)).mappings().first()
            if not root: return None
            # Put the root first even when an instrumented child reports an earlier timestamp.
            rows=conn.execute(select(spans).where(spans.c.trace_id==trace_id)
                .order_by(case((spans.c.span_id==root["root_span_id"],0),else_=1),spans.c.start_ns,spans.c.span_id)
                .limit(self.config.max_detail_spans)).mappings().all()
        return dict(trace=present(root),spans=[present(r) for r in rows],truncated=root["span_count"]>len(rows))
    def remove(self,trace_id):
        with self.engine.begin() as conn:
            return conn.execute(delete(traces).where(traces.c.trace_id==trace_id)).rowcount>0
    def prune(self,now_ns=None):
        cutoff=(time.time_ns() if now_ns is None else now_ns)-self.config.retention_days*86400*10**9
        with self.engine.begin() as conn:
            return conn.execute(delete(traces).where(traces.c.end_ns<cutoff)).rowcount
    def stats(self):
        cutoff=time.time_ns()-86400*10**9
        with self.engine.connect() as conn:
            conn.exec_driver_sql("BEGIN")
            n,good,failed,avg,recent=conn.execute(select(func.count(),func.sum(case((traces.c.status=="ok",1),else_=0)),
                func.sum(case((traces.c.status=="error",1),else_=0)),func.avg(traces.c.duration_ns),
                func.sum(case((traces.c.start_ns>=cutoff,1),else_=0))).select_from(traces)).one()
            p95=conn.scalar(select(traces.c.duration_ns).order_by(traces.c.duration_ns).offset(math.ceil(n*.95)-1).limit(1)) if n else None
        return dict(total=n,success=good or 0,failed=failed or 0,average_duration_ms=avg/10**6 if avg is not None else None,
                    p95_duration_ms=p95/10**6 if p95 is not None else None,recent_count=recent or 0)
