"""Isolated JVM worker for pinned public rule engines; JSON-lines protocol."""
import argparse
import json
import sys
import time


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--jar', required=True)
    p.add_argument('--engine', choices=['calcite', 'learned', 'llmr2'], required=True)
    args = p.parse_args()
    import jpype as jp
    jp.startJVM('-Xmx2g', classpath=[args.jar], convertStrings=True)
    system = jp.JClass('java.lang.System')
    system.setOut(system.err)  # Upstream Java diagnostics must not corrupt JSON stdout.
    if args.engine == 'calcite':
        engine = jp.JClass('rewriter.Rewriter')
        rules = sorted(str(r) for r in jp.JClass('rewriter.MyRules').NORMAL_RULES.keySet())
        array = jp.JClass('java.util.ArrayList')
    else:
        engine = jp.JClass('main.Rewriter')
        node = jp.JClass('main.Node')
        array = jp.JClass('com.alibaba.fastjson.JSONArray')
    for line in sys.stdin:
        start = time.monotonic()
        try:
            req = json.loads(line)
            if args.engine == 'calcite':
                selected = req.get('rules', rules)
                res = engine.rewrite(req['sql'], array(req['ddl']), array(selected), 1, 'PostgreSQL')
                if res.sql is None:
                    raise ValueError('Calcite returned null SQL')
                result = dict(status='generated', sql=str(res.sql), rules=list(res.rules),
                              configured_rules=selected)
            else:
                rewriter = engine(array.parseArray(json.dumps(req['schema'])))
                rel = rewriter.SQL2RA(req['sql'])
                cost = rewriter.getCostRecordFromRelNode(rel)
                if args.engine == 'learned':
                    root = node(req['sql'], rel, jp.JFloat(cost), rewriter, jp.JFloat(.1), None, 'original query')
                    best = root.UTCSEARCH(20, root, 1)
                    result = dict(status='generated', sql=str(best.state), original_estimated_cost=float(cost),
                                  rewrite_estimated_cost=float(rewriter.getCostRecordFromRelNode(best.state_rel)))
                elif req.get('operation') == 'plan':
                    writer = jp.JClass('java.io.StringWriter')()
                    printer = jp.JClass('java.io.PrintWriter')(writer)
                    level = jp.JClass('org.apache.calcite.sql.SqlExplainLevel').ALL_ATTRIBUTES
                    rel.explain(jp.JClass('org.apache.calcite.rel.externalize.RelWriterImpl')(printer, level, False))
                    printer.flush()
                    result = dict(status='generated', plan_text=str(writer.toString()), estimated_cost=float(cost))
                else:
                    # Released LLM-R2 rule_rewriter.java: one Hep program per rule,
                    # TOP_DOWN matching, five calls with the same input root.
                    current = rel
                    core = jp.JClass('org.apache.calcite.rel.rules.CoreRules')
                    prune = jp.JClass('org.apache.calcite.rel.rules.PruneEmptyRules')
                    for name in req['rules']:
                        rule = getattr(prune, name) if name.endswith('_INSTANCE') else getattr(core, name)
                        builder = jp.JClass('org.apache.calcite.plan.hep.HepProgramBuilder')()
                        builder.addRuleInstance(rule)
                        builder.addMatchOrder(jp.JClass('org.apache.calcite.plan.hep.HepMatchOrder').TOP_DOWN)
                        planner = jp.JClass('org.apache.calcite.plan.hep.HepPlanner')(builder.build())
                        for _ in range(5):
                            planner.setRoot(current)
                            rewritten = planner.findBestExp()
                        current = rewritten
                    dialect = jp.JClass('org.apache.calcite.sql.dialect.PostgresqlSqlDialect').DEFAULT
                    converter = jp.JClass('org.apache.calcite.rel.rel2sql.RelToSqlConverter')(dialect)
                    sql = req['sql'] if current.equals(rel) else str(converter.visitRoot(current).asStatement().toSqlString(dialect).getSql())
                    result = dict(status='generated', sql=sql, rules=req['rules'], original_estimated_cost=float(cost),
                                  rewrite_estimated_cost=float(rewriter.getCostRecordFromRelNode(current)))
        except Exception as error:
            result = dict(status='generation_error', error=str(error)[:4000])
        result['generation_seconds'] = time.monotonic() - start
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
