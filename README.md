# 企业内网 AI 代码检视平台

基于 `Django + MySQL + Redis + Celery` 的企业内网 AI 代码检视平台骨架，现已从“仅 MR 局部上下文”升级为“**全仓快照索引 + MR / 分支双检视入口**”。

> Public repository note: this project is prepared for public GitHub release. Do not commit real enterprise endpoints, internal IPs, absolute local paths, access tokens, OAuth credentials, database files, cloned repositories, model prompts containing private code, or generated runtime artifacts.

## 当前能力

- `POST /api/reviews/mr`：创建 `CodeArts MR` 检视任务，支持回写评论 / Issue。
- `POST /api/reviews/branch`：创建分支级检视任务，支持 `delta` / `full` 两种模式。
- Celery Worker 统一执行：拉代码、生成仓库快照、构建符号索引 / 调用边、按规则调用内网 OpenAI 兼容模型、去重落库。
- 全仓索引层使用 `tree-sitter`，一期覆盖 `Python / Java / C/C++ / Vue(script)`。
- 结果页支持同时查看 `MR` 与 `Branch` 问题；管理员可重试、取消、调优先级。
- 支持 Excel 导出、审计回复、状态流转、快照与模型原始结果归档。

## 核心架构

### 1. 全仓快照索引

- 新增 `Repository / RepositorySnapshot / SourceFileIndex / SymbolIndex / CallEdge / ReferenceEdge` 数据模型。
- 每次任务先构建或复用指定提交上的仓库快照，再由 MR / 分支流程共享。
- 调用链上下文不再临时靠 diff 正则拼接，而是从快照图谱中提取：
  - 变更符号定义
  - 入边 / 出边
  - import / include / Vue script 依赖
  - 关联符号代码片段

### 2. 检视范围

- `MR`：以 `origin/target...origin/source` diff 为种子，映射到全仓快照中的变更符号，再做规则检视。
- `Branch`：
  - `review_mode=delta`：只检视相对基线分支发生变更的符号。
  - `review_mode=full`：基于快照遍历整个分支的符号上下文，直接为后续“分支级代码检视”铺路。

### 3. 结果模型

- `ReviewResultMR`：保留 MR 回写字段。
- `ReviewResultBranch`：新增分支结果表，记录 `branch_name / baseline_branch / review_mode`。
- 两类结果共享去重规则与页面交互能力。

## API 摘要

### 创建 MR 检视

```bash
curl -X POST http://127.0.0.1:8000/api/reviews/mr \
  -H 'Content-Type: application/json' \
  -d '{
    "repo_url": "https://codearts.example.com/demo.git",
    "project_key": "DEMO",
    "mr_id": 42,
    "source_branch": "feature/login",
    "target_branch": "main",
    "write_back": true
  }'
```

### 创建分支检视

```bash
curl -X POST http://127.0.0.1:8000/api/reviews/branch \
  -H 'Content-Type: application/json' \
  -d '{
    "repo_url": "https://codearts.example.com/demo.git",
    "project_key": "DEMO",
    "source_branch": "feature/login",
    "target_branch": "main",
    "review_mode": "full",
    "write_back": false
  }'
```

## 本地启动

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py makemigrations
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
celery -A config worker -l info
```

## 默认约束

- 若未配置 MySQL，开发环境默认使用 SQLite，便于快速验证。
- 若未配置 CodeArts 或 LLM 凭据，相关步骤自动降级为空操作。
- `Vue` 一期仅解析 `.vue` 中的 `script` / `script setup` 代码块，不覆盖模板编译期语义。
- `tree-sitter` 提供的是“跨语言统一解析前端”，调用边解析目前偏工程实用，不承诺编译器级精度，但已经比原先 MR 局部正则方案更适合全仓 / 分支级演进。

## 公开发布安全检查

- 只提交 `.env.example`，不要提交 `.env`、真实密钥、令牌、证书、数据库文件或运行时目录。
- 文档与测试只使用 `example.com`、`localhost`、`127.0.0.1` 等占位地址。
- `runtime/`、`.venv/`、`db.sqlite3`、缓存、导出文件和克隆工作区已通过 `.gitignore` 排除。
- 发布前建议运行敏感信息扫描，例如检查绝对路径、内网 IP、令牌和私钥关键字。
