# 复现验证和交付

运行软件不需要本目录的工具。所有测试数据均放在`code/data`，该目录不提交、不打包。

- `source-metrics.py`：Python标准库，生成逐文件有效行数。
- `benchmark.py`：标准库，启动本机隔离HTTP服务，构造10000活动并执行20并发100次查询，写checks/benchmark.json。会覆盖最终基准文件，原初测与只改队列的记录另存。
- `restart-check.py`：标准库，实际启动、停止、重启产品进程后检查数据库、凭证及幂等结果。
- `ui-fixture.py 测试目录 [端口]`：启动独立UI验收服务，默认8084；文件控制时钟只存在于测试夹具，不属于产品API。
- `ui-check.cjs 测试目录`：Playwright+Chrome检查四角色界面并保存12张截图。每次使用新的测试目录；`UI_URL`指定夹具地址，`PLAYWRIGHT_MODULE`指定Playwright模块，`BROWSER_PATH`指定浏览器。默认路径为本机Codex bundled Playwright及Chrome。无需使用自己的浏览器账号。
- `build-report.py`：reportlab、Pillow、pypdf、pdf2image与Poppler；从report/实验报告.md生成纵向PDF和逐页QA图。字体使用本机宋体及黑体。依赖可由Codex bundled Python提供；其他机器需安装这些开发依赖。
- `package-submission.py`：pypdf，且Node需在PATH；按白名单打包并核验哈希，在解压后的源码上构建、执行31项测试，不打包开发工具及数据库。

代码风格：`ruff check lab3/code lab3/tools`、`ruff format --check lab3/code lab3/tools`；前端`prettier --check lab3/code/web lab3/tools/ui-check.cjs`。本次工具版本Ruff0.17.3、Prettier3.6.2，仅用于开发。运行时仍只用Python标准库。

UML08渲染使用PlantUML1.2026.0，01-07复制设计基线的PNG/PUML。渲染器从Maven Central下载到临时目录，不加入Git或提交包。
