BEGIN TRANSACTION;
CREATE TABLE chunks (
    chunk_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL, text TEXT NOT NULL,
    line_start INTEGER NOT NULL, line_end INTEGER NOT NULL,
    char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
    UNIQUE(workspace_id, meeting_id, ordinal),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
INSERT INTO "chunks" VALUES('c_f84bf8fc21a43a4fc479cb15','local','m_eaa7da8f9013470d9acff5ab59a74996',0,'[10:00] 主持人：确定由小王在下周五前提交测试报告。
[10:01] 小王：确认由我提交测试报告。',1,2,0,52);
CREATE TABLE events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL,
    event TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL,
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
INSERT INTO "events" VALUES(1,'local','r_f3fa74284a2c4d829d89676741fe148b','run.created','{"mode":"actions"}','2026-10-07T09:42:06.108510+00:00');
INSERT INTO "events" VALUES(2,'local','r_f3fa74284a2c4d829d89676741fe148b','model.usage','{"outcome":"completed","provider":"scripted","requests":1,"stage":"plan"}','2026-10-07T09:42:06.122808+00:00');
INSERT INTO "events" VALUES(3,'local','r_f3fa74284a2c4d829d89676741fe148b','node.completed','{"node":"plan"}','2026-10-07T09:42:06.124603+00:00');
INSERT INTO "events" VALUES(4,'local','r_f3fa74284a2c4d829d89676741fe148b','retrieval.selected','{"context_chars":52,"max_chars":6000,"max_window_chars":3000,"query_sources":[{"query":"整理行动项。","ranked_ordinals":[],"rrf_weight":1.0,"source":"original"},{"query":"小王 提交测试报告 下周五","ranked_ordinals":[0],"rrf_weight":1.0,"source":"planned"}],"selected":[{"char_end":52,"char_start":0,"chunk_id":"c_f84bf8fc21a43a4fc479cb15","ordinal":0,"reasons":["planned_query_coverage","rrf"],"source_chunk_ids":["c_f84bf8fc21a43a4fc479cb15"],"source_ordinals":[0]}],"selected_ordinals":[0],"source_chunk_count":1,"source_ordinals":[0],"strategy_version":"question-rrf-temporal-v2","temporal_intent":false,"top_k":6}','2026-10-07T09:42:06.127899+00:00');
INSERT INTO "events" VALUES(5,'local','r_f3fa74284a2c4d829d89676741fe148b','node.completed','{"node":"retrieve"}','2026-10-07T09:42:06.129717+00:00');
INSERT INTO "events" VALUES(6,'local','r_f3fa74284a2c4d829d89676741fe148b','model.usage','{"outcome":"completed","provider":"scripted","requests":1,"stage":"draft"}','2026-10-07T09:42:06.131639+00:00');
INSERT INTO "events" VALUES(7,'local','r_f3fa74284a2c4d829d89676741fe148b','node.completed','{"node":"draft"}','2026-10-07T09:42:06.133478+00:00');
INSERT INTO "events" VALUES(8,'local','r_f3fa74284a2c4d829d89676741fe148b','validation.checked','{"attempt":1,"errors":[]}','2026-10-07T09:42:06.137094+00:00');
INSERT INTO "events" VALUES(9,'local','r_f3fa74284a2c4d829d89676741fe148b','node.completed','{"node":"validate"}','2026-10-07T09:42:06.138532+00:00');
INSERT INTO "events" VALUES(10,'local','r_f3fa74284a2c4d829d89676741fe148b','node.completed','{"node":"proposal"}','2026-10-07T09:42:06.142605+00:00');
CREATE TABLE external_imports (
    workspace_id TEXT NOT NULL, source_key TEXT NOT NULL,
    meeting_id TEXT NOT NULL, input_hash TEXT NOT NULL,
    PRIMARY KEY(workspace_id, source_key),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE meeting_metadata (
    workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL, segments TEXT NOT NULL,
    PRIMARY KEY(workspace_id, meeting_id),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
CREATE TABLE meetings (
    meeting_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL,
    title TEXT NOT NULL, meeting_date TEXT NOT NULL, transcript TEXT NOT NULL,
    created_at TEXT NOT NULL, UNIQUE(workspace_id, meeting_id)
);
INSERT INTO "meetings" VALUES('m_eaa7da8f9013470d9acff5ab59a74996','local','版本化审批基础任务','2026-10-07','[10:00] 主持人：确定由小王在下周五前提交测试报告。
[10:01] 小王：确认由我提交测试报告。','2026-10-07T09:42:06.103643+00:00');
CREATE TABLE proposals (
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, proposal_hash TEXT NOT NULL,
    actions TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','executed')),
    decision TEXT CHECK(decision IN ('approve','reject')), created_at TEXT NOT NULL,
    decided_at TEXT, executed_at TEXT,
    PRIMARY KEY(workspace_id, run_id),
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
INSERT INTO "proposals" VALUES('local','r_f3fa74284a2c4d829d89676741fe148b','b08ca171c2dfac533ebd0b9c78746a09e551b731f44d08a3fc023a599ba6143c','[{"citations":[{"chunk_id":"c_f84bf8fc21a43a4fc479cb15","quote":"[10:00] 主持人：确定由小王在下周五前提交测试报告。"}],"due_date":"下周五","owner":"小王","title":"提交测试报告"}]','approved','approve','2026-10-07T09:42:06.141261+00:00','2026-10-07T09:42:45.571088+00:00',NULL);
CREATE TABLE run_metadata (
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, retrieval_filters TEXT NOT NULL,
    PRIMARY KEY(workspace_id, run_id),
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
CREATE TABLE runs (
    run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
    question TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('qa', 'actions')),
    idempotency_key TEXT NOT NULL, input_hash TEXT NOT NULL,
    status TEXT NOT NULL, result TEXT, error TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    UNIQUE(workspace_id, run_id), UNIQUE(workspace_id, idempotency_key),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
INSERT INTO "runs" VALUES('r_f3fa74284a2c4d829d89676741fe148b','local','m_eaa7da8f9013470d9acff5ab59a74996','整理行动项。','actions','recovery-fx05','b75a012d847a0c690d0692e427926a1518976ed44179830b30cb02f5755d032a','awaiting_approval','{"coverage_review":{},"draft":{"actions":[{"citations":[{"chunk_id":"c_f84bf8fc21a43a4fc479cb15","quote":"[10:00] 主持人：确定由小王在下周五前提交测试报告。"}],"due_date":"下周五","owner":"小王","title":"提交测试报告"}],"answer":[],"insufficient_evidence":false,"uncertainties":[]},"draft_history":[{"attempt":1,"coverage_review":null,"draft":{"actions":[{"citations":[{"chunk_id":"c_f84bf8fc21a43a4fc479cb15","quote":"[10:00] 主持人：确定由小王在下周五前提交测试报告。"}],"due_date":"下周五","owner":"小王","title":"提交测试报告"}],"answer":[],"insufficient_evidence":false,"uncertainties":[]},"validation_errors":[]}],"evidence":[{"char_end":52,"char_start":0,"chunk_id":"c_f84bf8fc21a43a4fc479cb15","chunking_version":null,"line_end":2,"line_start":1,"meeting_id":"m_eaa7da8f9013470d9acff5ab59a74996","ordinal":0,"parent_id":null,"search_context_reason":null,"search_context_spans":[],"search_text":null,"segments":[],"speaker":null,"speakers":[],"text":"[10:00] 主持人：确定由小王在下周五前提交测试报告。\n[10:01] 小王：确认由我提交测试报告。","timestamp_end":null,"timestamp_start":null,"topic":null}],"limitations":["引用校验仅证明 quote 来自本次检索原文，不证明结论被原文语义蕴含。","负责人和日期的字面匹配无法识别否定、转述或指代；创建任务前必须人工审核。","检索可能遗漏上下文；无充分证据时应补充原文或问题。"],"plan":{"aspects":[],"queries":["小王 提交测试报告 下周五"],"rationale":"合成恢复验收"},"proposal_hash":"b08ca171c2dfac533ebd0b9c78746a09e551b731f44d08a3fc023a599ba6143c","repair_count":0,"retrieval_diagnostics":{"context_chars":52,"max_chars":6000,"max_window_chars":3000,"query_sources":[{"query":"整理行动项。","ranked_ordinals":[],"rrf_weight":1.0,"source":"original"},{"query":"小王 提交测试报告 下周五","ranked_ordinals":[0],"rrf_weight":1.0,"source":"planned"}],"selected":[{"char_end":52,"char_start":0,"chunk_id":"c_f84bf8fc21a43a4fc479cb15","ordinal":0,"reasons":["planned_query_coverage","rrf"],"source_chunk_ids":["c_f84bf8fc21a43a4fc479cb15"],"source_ordinals":[0]}],"selected_ordinals":[0],"source_chunk_count":1,"source_ordinals":[0],"strategy_version":"question-rrf-temporal-v2","temporal_intent":false,"top_k":6},"review_required":false,"usage":[{"outcome":"completed","provider":"scripted","requests":1,"stage":"plan"},{"outcome":"completed","provider":"scripted","requests":1,"stage":"draft"}],"validation_errors":[]}',NULL,'2026-10-07T09:42:06.106101+00:00','2026-10-07T09:42:06.148555+00:00');
CREATE TABLE tasks (
    task_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, run_id TEXT NOT NULL,
    proposal_hash TEXT NOT NULL, action_index INTEGER NOT NULL,
    title TEXT NOT NULL, owner TEXT NOT NULL, due_date TEXT, citations TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL,
    UNIQUE(workspace_id, run_id, action_index),
    FOREIGN KEY(workspace_id, run_id) REFERENCES proposals(workspace_id, run_id)
);
CREATE INDEX events_scope_run ON events(workspace_id, run_id, event_id);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('events',10);
COMMIT;
