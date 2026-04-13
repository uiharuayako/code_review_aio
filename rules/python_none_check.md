请只检查 Python 代码中是否存在使用 `== None` 或 `!= None` 的情况。

输出必须是 JSON：
- 若无问题：`{"has_issue": false, "message": []}`
- 若有问题：`message` 中每项包含 `rule_id`、`language`、`file_path`、`start_line`、`end_line`、`function_name`、`code_snippet`、`issue_detail`、`suggestion`、`justification`

要求：
- `issue_detail`、`suggestion`、`justification` 使用简体中文
- 仅在证据 100% 确凿时报告
- 不要输出额外说明
