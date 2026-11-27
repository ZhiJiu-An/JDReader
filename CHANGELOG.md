# Changelog

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 与 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [0.1.0] - 2026-11-27

首个公开版本。

### 新增

- JD 采集：粘贴岗位链接，归档标题、公司、薪资、城市与完整 JD。
- 会话同步：读取 BOSS 聊天列表，识别「有交换 / 已投递」等状态。
- 跟进看板：已读未回、待跟进、已投递分组；阈值可配置（默认 1 / 3 / 3 天）。
- 批量已跟进：勾选会话批量标记，新消息到达后自动恢复。
- JD 多维筛选：关键词 + 公司 + 城市 + 薪资区间叠加筛选。
- 面试记录：记录公司、轮次、时间、备注与结果。
- Excel 导出：导出跟进台账与 JD 列表。

### 技术

- 纯 Python 标准库实现，无第三方依赖。
- 本地服务仅监听 `127.0.0.1`，数据保存在本机 SQLite。
- 使用独立 Chrome 配置目录，不影响日常浏览器。

### 已知限制

- 页面解析依赖 BOSS 直聘当前结构，改版后可能需要适配。
- 会话最后时间只有日期粒度，「已跟进」同日新消息次日恢复。
- 已在 macOS 验证；Windows / Linux 尚未充分测试。

[Unreleased]: https://github.com/ZhiJiu-An/JDReader/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/ZhiJiu-An/JDReader/releases/tag/v0.1.0
