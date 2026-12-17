# 读这份源码

这份快照记录的是 **Windows Beta 2** 这个阶段。整理时，GitHub 仓库保持私有，未设为只读。旧提交历史、真实对话、个人任务、本机路径与配置、账号日志、运行记录和安装包都没有随附。

想知道为什么做它、还有哪些问题没试完，可以先读[项目手记](<../README.md>)和[从 Persistent 到 Synapse](<STORY.md>)。想看看那些想法在代码里长什么样，可以从下面两句话开始。

## 一句话，加上「举个例子」

在 Windows 上用 PowerShell 7 进入仓库根目录。以下示例用 Python 3.12，不需要登录、调用模型或安装桌面程序。

```powershell
python -X utf8 -B -c "from runtime.intent import correction
for line in ('举个例子，把西站改成东站。', '把西站改成东站。'):
    print(correction(line, ()), line)"
```

```text
False 举个例子，把西站改成东站。
True 把西站改成东站。
```

第一句命中了[讨论和举例的规则](<../runtime/intent.py#L21-L29>)。第二句才被[改口判断](<../runtime/intent.py#L171-L180>)识别为明确修改。这个函数只回答「像不像一次改口」，不会选稿、改文件，也不能证明稿子最后写对了地点。

## 改了主意，原先的暂停还算数吗？

早期工作区把[暂停和完成](<../workspace/synapse.py#L14>)分开记录，分别是 `paused` 和 `done`。拿露营清单试一下。[工作区创建器](<../create_workspace.py>)会在指定位置新建目录，这里选系统临时目录。依次记录要求、暂停和改口，再从新进程读回结果。`--at` 后的数字是写入前应有的记录条数。

```powershell
$demo = Join-Path $env:TEMP ('synapse-' + [guid]::NewGuid().ToString('N'))
python -X utf8 -B create_workspace.py $demo
$tool = Join-Path $demo 'synapse.py'

python -X utf8 -B $tool start camp --source '水 3 瓶，头灯 2 盏，先记下' `
  --goal '露营清单' --stage '只记要求' --scope '仅本地示例' `
  --need 'water=水 3 瓶' --need 'lamp=头灯 2 盏' --next '暂停等确认'
python -X utf8 -B $tool log camp --at 1 --state paused `
  --action '只登记要求，暂不写清单' --proof '按第一条要求暂停' --next '等我说继续'
python -X utf8 -B $tool change camp --at 2 --source '水改成 5 瓶，其他照旧' `
  --need 'water=水 5 瓶' --impact '只改饮水数量' --next '等我说继续'
python -X utf8 -B $tool show camp
```

最后应看到 **水 5 瓶、头灯 2 盏，任务仍为暂停**。改口那一步没有再传 `--state paused`。[记录程序](<../workspace/synapse.py#L109-L162>)只替换变动的要求，保留原先的暂停状态。示例在 `$demo` 下留下本地记录，不生成清单，也不测试模型能否自己理解「继续」。

## 其余入口

| 想看什么 | 从这里读 |
| --- | --- |
| 最早的 Codex 工作区如何区分讨论、委托和接续 | [工作约定](<../workspace/AGENTS.md>) · [记录工具用法](<../workspace/用法.md>) |
| 桌面端如何显示项目、稿件和工作进度 | [项目导航](<../desktop/web/projects.js>) · [工作与成果](<../desktop/web/work.js>) · [本机服务](<../desktop/service.py>) |
| 哪些约定可以沿用，改口后按什么处理 | [记忆范围](<../runtime/memory.py>) · [任务处理](<../runtime/beta.py>) |
| 连接、后台任务和 Windows 窗口各在哪里 | [连接入口](<../plan/__main__.py>) · [后台工作](<../desktop/background.py>) · [窗口宿主](<../windows/Window.cs>) |

## 离线检查与构建

```powershell
python -X utf8 -B -m unittest discover -s checks -p 'test_*.py'
```

[核验器测试](<../checks/test_check.py>)和[离线复查测试](<../checks/test_review.py>)用合成材料检查写错对象、重复操作、证据缺失等情况。它们不验证真实登录、模型回答质量或长时间运行。自主选法和经验迁移的后续实验也不在这个版本里。

如需研究 Windows x64 的构建方式，先查看参数：

```powershell
python -X utf8 -B windows/build.py --help
```

实际构建请用干净的 Git 工作树，只需有快照本身的提交，不需要原开发历史。直接解压的源码 ZIP 缺少 Git 信息，无法按此流程构建。[构建脚本](<../windows/build.py>)从 Git 读取已提交的源码，按固定路径查找 Visual Studio 2022 Community 的 Roslyn 和 .NET Framework 4.8 工具链。另需准备 Python、Node.js、WebView2 的三个离线包，版本和校验值见[依赖清单](<../windows/build.py#L13-L23>)。用 `--cache` 指向缓存目录，`--output` 指向尚不存在的新目录。运行桌面版还需要 WebView2 Runtime。

界面字体和图标的[第三方声明](<../desktop/web/licenses/>)随源码保留。项目原创代码与文档按 [MIT 许可证](<../LICENSE>) 发布；第三方资产仍按各自许可证分发。
