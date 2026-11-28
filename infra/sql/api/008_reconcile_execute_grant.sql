-- API DB: 修复 007 的执行授权顺序。
--
-- PostgreSQL 在 ALTER FUNCTION ... OWNER TO 时会撤销旧 owner 的显式授权，
-- 所以 007 里“先 grant 后改 owner”会让 invest_api 失去 EXECUTE，
-- API 进程的对账循环会报 permission denied。这里补授一次，幂等。
begin;

grant execute on function pending_reconcile_messages(integer) to invest_api;

commit;