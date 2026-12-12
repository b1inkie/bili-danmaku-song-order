# Portkeeper 本机接入

登记文件 `dev-services.json`，端口申请文件 `port-request.json`。项目 ID：`bili-danmaku-song-order`。
解释器 `C:\minicoda\python.exe`，cwd `D:\ai\bili-danmaku-song-order`。

## 当前登记

| 服务 ID | 固定逻辑名称 | 功能 | 申请获得的首选HTTP端口 |
|---|---|---|---|
| `gui` | `main` | 正常点歌台，账号与主题持久保存 | 3004 |
| `preview` | `preview` | 离线预览，不登录、不连接播放器 | 3005 |

以上是本次 `ports request` 返回的真实值，不是代码常量。运行入口支持任意传入的有效端口；配置为 `allocate`，最终必须读取 `start` 返回的实际 ports。HTTP仅绑定127.0.0.1，主窗/工坊/小窗共享资源地址，分配值绑定失败就退出，不擅自换号或关闭占用者。

管理器当前不传 `${instanceName}`，所以登记参数明确写了 `--service gui --name main` 与 `--service preview --name preview`。**更换CLI实例显示名称不会创建另一个逻辑档案**：同服务仍指向上述固定名称，新执行入口时会安全替换该名称的旧实例。不能通过改名为preview-2绕过关闭失败。确需并行时，应显式为另一份项目服务定义设置独立 `--name`，重新申请全量端口再登记；不要用运行ID当作稳定名称。

## 启动与安全重启

启动文件 `.dev-services/start.py` 由上述Python直接执行，不另开CMD、不detach，保留日志与非零失败码。示例为一次前台调用（由调用方提供实际可用的端口）：

```powershell
C:\minicoda\python.exe -u -X utf8 .dev-services/start.py --service gui --name main --port <实际端口>
C:\minicoda\python.exe -u -X utf8 .dev-services/start.py --service preview --name ai-test --port <实际端口>
```

`--name` 默认GUI为main、预览为preview；直接启动可以省略 `--instance`，自动生成本次运行ID。Portkeeper传入 `${instanceId}` 只用于记录与停止本次运行。

入口内置完整流程，不要求调用方手动停旧：

1. 按实际项目目录 + service + name 定位逻辑档案，跨进程文件锁串行执行查旧、停旧、等待退出、绑定和记录。
2. 校验项目/服务/名称、PID创建时间、解释器路径及认证控制接口身份；PID复用、记录损坏或权限不足均拒绝继续。
3. 复用项目关闭函数，只关闭该逻辑实例，等待原进程树实际退出。停止失败、超时、未保存工坊或归属不明时，新启动失败，不强杀、不换号绕过。
4. 对新进程保持前台。运行锁防止无记录的活实例被覆盖；旧进程清理只按自己的随机令牌清理身份，不删除新运行记录。
5. 正常退出后的身份记录保留，供下一次验证陈旧记录及残余子进程，不能仅因控制接口无响应就删除记录并继续。

Portkeeper的 `start` 对同名同配置运行实例仍可能直接复用，**复用不表示执行了重启**。需要托管重启时先正常stop再start；直接调用项目文件时，入口自身仍执行先停后启，不绕过管理器另开长期脱管服务。

## 持久数据与旧版迁移边界

数据位置改为 `artifacts/portkeeper/profiles/<service>/<name>/`，包含 `data/`（config、黑名单）、`themes/` 和 `webview/`。同名重启、端口变化、运行ID变化均保留同一份数据；GUI和离线预览相互隔离，不覆盖普通 `start_gui.bat` 数据。目录Git忽略，可能含Cookie，不要分享。

旧接入的 `artifacts/portkeeper/<旧instanceId>/` 文件保留，不自动选择或混合其中账号和主题；新稳定档案首次可能需要登录。旧数据没有被删除，也不会覆盖现有主程序账号。

## 关闭与外部资源

`.dev-services/stop.py --service <gui或preview> --name <稳定名称> --port <本次实际端口> --instance <本次运行ID>`。

停止文件在同一cwd执行，核对运行ID和端口，仅请求本实例的认证回环接口，等待已记录进程树退出后返回0；Portkeeper超时为5000ms。工坊有未保存修改则拒绝停止，需要先保存或关闭工坊。身份令牌不放命令行、不通过静态资源提供；身份接口也需认证。失败不强杀。后台强制退出无法承诺保存草稿。

网易云9223为外部固定CDP依赖，不属于本项目监听端口，不申请、不自动换号。托管入口禁止启动外部网易云，避免其加入Job随服务停止；需要时先从普通启动器启动控制模式，管理器不接管或停止已有网易云。多个正常实例可能控制同一个播放器，不承诺播放器隔离，不宜同时启用消费队列。

离线预览禁用登录、播放器、自动程序更新；手动在线主题库仍可下载至预览自己的主题目录。

## 申请、登记与日常操作

使用当前标准CLI的绝对路径，按UTF-8读取JSON，检查ok/error/code：

```powershell
$pk = 'D:\ai\service_port_conflict\src-tauri\target\debug\portkeeper-cli.exe'
& $pk ports request 'D:\ai\bili-danmaku-song-order\port-request.json'
# 将返回的data.ports逐项填入dev-services.json；凭据不写入该定义。
& $pk register 'D:\ai\bili-danmaku-song-order\dev-services.json' --lease <本次leaseId>
& $pk start bili-danmaku-song-order gui main
& $pk start bili-danmaku-song-order preview preview
& $pk list
& $pk logs <返回instanceId>
& $pk stop <返回instanceId>
```

申请为管理器内短期保留，不是系统独占。成功登记已消费凭据，不重复用；未登记且放弃或过期前用 `ports cancel <leaseId>`。再次更新登记先核实运行实例，不能误停用户或其他项目。只清理本次新建的AI测试实例。

`processRunning`只表示进程存活；本项目 `/_portkeeper/status` 的ready才表示前端桥接完成。CLI入口路径的 `\\?\` 兼容处理仍由项目start在导入.NET前完成。

验证：`python -m unittest tests.test_managed_service -v`；`python scripts/verify/verify_managed_restart.py` 使用有界子进程替代GUI寿命，仅测试真实锁、认证身份、安全重启和并发，不登录或连接播放器。另使用Portkeeper实际预览检查窗口桥接、资源端口和原生图标。
