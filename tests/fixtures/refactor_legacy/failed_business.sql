BEGIN TRANSACTION;
CREATE TABLE chunks (
    chunk_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, meeting_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL, text TEXT NOT NULL,
    line_start INTEGER NOT NULL, line_end INTEGER NOT NULL,
    char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
    UNIQUE(workspace_id, meeting_id, ordinal),
    FOREIGN KEY(workspace_id, meeting_id) REFERENCES meetings(workspace_id, meeting_id)
);
INSERT INTO "chunks" VALUES('c_7bd04793cab5befb4a0a7398','local','m_ca5c627f6d4748f0b6a181e44a787239',0,'[10:00] 主持人：确定由小王在下周五前提交测试报告。
[10:01] 小王：确认由我提交测试报告。',1,2,0,52);
CREATE TABLE events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL,
    event TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL,
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
INSERT INTO "events" VALUES(1,'local','r_21bdaa37d4974698a730bdd413d780a5','run.created','{"mode":"actions"}','2026-10-07T09:45:01.044381+00:00');
INSERT INTO "events" VALUES(2,'local','r_21bdaa37d4974698a730bdd413d780a5','model.usage','{"outcome":"completed","provider":"scripted","requests":1,"stage":"plan"}','2026-10-07T09:45:01.052368+00:00');
INSERT INTO "events" VALUES(3,'local','r_21bdaa37d4974698a730bdd413d780a5','node.completed','{"node":"plan"}','2026-10-07T09:45:01.054143+00:00');
INSERT INTO "events" VALUES(4,'local','r_21bdaa37d4974698a730bdd413d780a5','retrieval.selected','{"context_chars":52,"max_chars":6000,"max_window_chars":3000,"query_sources":[{"query":"整理行动项。","ranked_ordinals":[],"rrf_weight":1.0,"source":"original"},{"query":"小王 提交测试报告 下周五","ranked_ordinals":[0],"rrf_weight":1.0,"source":"planned"}],"selected":[{"char_end":52,"char_start":0,"chunk_id":"c_7bd04793cab5befb4a0a7398","ordinal":0,"reasons":["planned_query_coverage","rrf"],"source_chunk_ids":["c_7bd04793cab5befb4a0a7398"],"source_ordinals":[0]}],"selected_ordinals":[0],"source_chunk_count":1,"source_ordinals":[0],"strategy_version":"question-rrf-temporal-v2","temporal_intent":false,"top_k":6}','2026-10-07T09:45:01.057372+00:00');
INSERT INTO "events" VALUES(5,'local','r_21bdaa37d4974698a730bdd413d780a5','node.completed','{"node":"retrieve"}','2026-10-07T09:45:01.058525+00:00');
INSERT INTO "events" VALUES(6,'local','r_21bdaa37d4974698a730bdd413d780a5','node.failed','{"code":"NODE_EXECUTION_FAILED","node":"draft"}','2026-10-07T09:45:01.060512+00:00');
INSERT INTO "events" VALUES(7,'local','r_21bdaa37d4974698a730bdd413d780a5','run.failed','{"code":"WORKFLOW_EXECUTION_FAILED","retryable":true}','2026-10-07T09:45:01.069780+00:00');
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
INSERT INTO "meetings" VALUES('m_ca5c627f6d4748f0b6a181e44a787239','local','版本化审批基础任务','2026-10-07','[10:00] 主持人：确定由小王在下周五前提交测试报告。
[10:01] 小王：确认由我提交测试报告。','2026-10-07T09:45:01.040087+00:00');
CREATE TABLE proposals (
    workspace_id TEXT NOT NULL, run_id TEXT NOT NULL, proposal_hash TEXT NOT NULL,
    actions TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','executed')),
    decision TEXT CHECK(decision IN ('approve','reject')), created_at TEXT NOT NULL,
    decided_at TEXT, executed_at TEXT,
    PRIMARY KEY(workspace_id, run_id),
    FOREIGN KEY(workspace_id, run_id) REFERENCES runs(workspace_id, run_id)
);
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
INSERT INTO "runs" VALUES('r_21bdaa37d4974698a730bdd413d780a5','local','m_ca5c627f6d4748f0b6a181e44a787239','整理行动项。','actions','recovery-fx05','7c4185d3e80ae11641c518412a3013aae10fde30118c36ae977116a12eec315e','failed','{"evidence":[{"char_end":52,"char_start":0,"chunk_id":"c_7bd04793cab5befb4a0a7398","chunking_version":null,"line_end":2,"line_start":1,"meeting_id":"m_ca5c627f6d4748f0b6a181e44a787239","ordinal":0,"parent_id":null,"search_context_reason":null,"search_context_spans":[],"search_text":null,"segments":[],"speaker":null,"speakers":[],"text":"[10:00] 主持人：确定由小王在下周五前提交测试报告。\n[10:01] 小王：确认由我提交测试报告。","timestamp_end":null,"timestamp_start":null,"topic":null}],"limitations":["引用校验仅证明 quote 来自本次检索原文，不证明结论被原文语义蕴含。","负责人和日期的字面匹配无法识别否定、转述或指代；创建任务前必须人工审核。","检索可能遗漏上下文；无充分证据时应补充原文或问题。"],"plan":{"aspects":[],"queries":["小王 提交测试报告 下周五"],"rationale":"合成恢复验收"},"repair_count":0,"retrieval_diagnostics":{"context_chars":52,"max_chars":6000,"max_window_chars":3000,"query_sources":[{"query":"整理行动项。","ranked_ordinals":[],"rrf_weight":1.0,"source":"original"},{"query":"小王 提交测试报告 下周五","ranked_ordinals":[0],"rrf_weight":1.0,"source":"planned"}],"selected":[{"char_end":52,"char_start":0,"chunk_id":"c_7bd04793cab5befb4a0a7398","ordinal":0,"reasons":["planned_query_coverage","rrf"],"source_chunk_ids":["c_7bd04793cab5befb4a0a7398"],"source_ordinals":[0]}],"selected_ordinals":[0],"source_chunk_count":1,"source_ordinals":[0],"strategy_version":"question-rrf-temporal-v2","temporal_intent":false,"top_k":6},"review_required":false,"usage":[{"outcome":"completed","provider":"scripted","requests":1,"stage":"plan"}],"validation_errors":[]}','{"code":"WORKFLOW_EXECUTION_FAILED","retryable":true}','2026-10-07T09:45:01.042135+00:00','2026-10-07T09:45:01.067419+00:00');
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
INSERT INTO "sqlite_sequence" VALUES('events',7);
COMMIT;
