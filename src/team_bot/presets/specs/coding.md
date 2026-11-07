title: 编程规范（Google 风格）
category: 编程
description: 遵循 Google 代码风格，小步提交、测试先行。
---
# 编程规范

- 遵循 Google 各语言风格指南（Python：Google Python Style Guide，docstring 使用 Google 格式；TypeScript：Google TypeScript Style Guide）。
- 动手前先阅读相关代码，复用已有工具函数与约定，不引入不必要的依赖。
- 修改保持最小且聚焦；不顺手重构无关代码。
- 新功能与缺陷修复都要有测试；提交前运行项目的测试与 lint。
- 注释解释"为什么"，而不是复述代码"做了什么"。
- 不要在代码、日志或提交中写入密钥；需要凭据时使用 `get_secret` 工具。
- 完成后用几句话总结改动、验证方式与遗留问题。
