# 归位 · 桌面悬浮收纳盒（原生桌面版）

归位现在直接铺在 Windows 桌面上：隐藏系统桌面图标后，用一张透明桌面画布显示可折叠的收纳盒和自由摆放的图标。全部用 Python/Tkinter 原生绘制，**不使用 Edge、不启动本地服务、不监听端口、不联网**。

## 立即使用

1. 在**资源管理器**里进入本目录，双击 `启动归位.lnk`（直接调用内置 `pythonw.exe`，不经过 PowerShell，不受脚本签名策略影响）。若快捷方式被安全软件拦截，可按 `Win + R` 粘贴下面这一行直接运行：

   ```text
   "C:\Users\hubsnd\Documents\deepseek-harness\default-workspace\guiwei\runtime\python\pythonw.exe" "C:\Users\hubsnd\Documents\deepseek-harness\default-workspace\guiwei\desktop.pyw"
   ```

   也可以用普通 PowerShell 窗口运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\启动归位.ps1`。**不要在 DeepSeek 的终端/沙箱里启动**：低完整性令牌（Low Integrity）会让 Windows 拒绝隐藏桌面图标、发消息给资源管理器，甚至拒绝写入 HKCU 图标开关；应用会弹出提示并在 `data\error.log` 记录这一情况。不要直接右键「使用 PowerShell 运行」：本机执行策略会按未数字签名拒绝 `.ps1`。
2. 右上角会出现一个置顶的朱砂「归」印按钮。点它打开菜单：新建收纳盒、按类型归位、全部折叠、重新排列桌面盒子、使用说明、退出归位。
3. 按住收纳盒的标题栏、留白或边框即可把盒子拖到桌面任意位置；拖动卡片可在盒子之间移动，也可以直接放到桌面空白处「自由摆放」；松手后位置会记住。双击卡片打开原文件，右键卡片可打开所在位置或移至某个盒子。
4. 放在桌面上的卡片可以再次自由拖动；拖进任意盒子就回到盒中，拖进「待归位」就解除归盒。滚轮可在较长的盒子里滚动。

启动时应用会临时隐藏 Windows 的桌面图标层：只向桌面图标视图 `SHELLDLL_DefView` 发送一次「显示桌面图标」切换指令（与右键菜单同一指令），失败时再临时隐藏该视图窗口；退出时自动恢复原状态。这是运行时窗口显示状态，不改系统文件。若仍看到原桌面图标，可右键桌面 → 查看 → 手动取消勾选「显示桌面图标」，再退出并重新启动归位；退出归位时点右上角「归」印 →「退出归位（恢复桌面图标）」。

> 为什么不能直接右键运行？本机的 PowerShell 执行策略要求脚本签名；`.ps1` 是我们自己写的未签名脚本，右键「使用 PowerShell 运行」会被策略拦下。上面命令里的 `-ExecutionPolicy Bypass` 仅对这一次进程生效，不修改系统执行策略或其他设置。`启动归位.ps1` 内部用 `Start-Process` 直接拉起内置 `pythonw.exe` 与 `desktop.pyw`，不经过脚本宿主、不写注册表或启动项。

## 它能做什么

- **桌面悬浮层**：透明背景让壁纸可见；收纳盒和卡片是真正画在桌面上的原生 Canvas 内容，位于普通窗口下方，不抢焦点、不出现在任务栏。
- **高 DPI 清晰渲染**：启动时开启 Windows 的 Per-Monitor V2 DPI 感知，界面按物理像素重新绘制，不再被系统把整窗位图拉伸；当前 2560×1600、150% 缩放下字体、图标和圆角均为原生清晰度。
- **macOS 式自由拖动**：卡片可以放到桌面任意位置；盒子也可拖动到任意位置；位置按比例保存在 `data\desktop.json`，屏幕分辨率变化后也会保持相对位置。拖到盒子/待归位上则正常归盒。主菜单里的「重新排列桌面盒子」可一键整理各窗口。
- **可折叠**：点击盒子标题（或右侧箭头）折叠/展开；右上角「···」编辑盒子名字、颜色、删除；删除只解散盒子，文件不动。
- **按类型归位**：主菜单 →「按类型归位…」，预览并逐组勾选，确认后自动建盒。
- **随时撤销**：拖拽、批量归位、删除盒子、自由摆放后，底部提示条的「撤销」可恢复上一步。
- **右键菜单**：打开、打开所在位置、移至某个收纳盒、移回待归位。
- **省电的桌面变更监听**：用 Windows 的 `ReadDirectoryChangesW` 文件变化通知（后台线程等系统通知）代替每 1.8 秒轮询；另有 30 秒一次的轻量兜底扫描。桌面上新增的快捷方式、文件、文件夹会在约半秒内自动出现在「待归位」并提取真实图标，不需要逐项授权或白名单，也不需要重启应用；改名、删除同样自动同步。
- **自由摆放位置属于状态的一部分**：可以撤销；项目从桌面删除时会自动清理对应记录。

## 文件安全

- **不移动、不重命名、不删除任何桌面文件。** 只读取名字、图标、大小和修改时间，在 `data\state.json` 记得「谁放在哪里」。
- **打开的是原文件。** 双击或右键「打开」直接调用 Windows 文件关联；归位不复制文件。
- **完全本机、无网络。** 没有本地服务器或端口；不上传任何桌面信息。
- **不改系统文件、不写开机启动项、不创建注册表项。** 桌面图标的显示/隐藏仅通过 Explorer 的「显示桌面图标」视图开关在运行时切换，退出时按原值恢复；启动入口只读取应用目录。
- **数据位置**：`data\state.json`（盒子、项目归属、自由坐标）、`data\desktop.json`（盒子/待归位窗口位置）、`data\icons\`（真实图标缓存）、`data\error.log`（错误日志）。删除 `state.json` 可重置盒子；删除 `desktop.json` 可重置盒子位置。

当前扫描「我的桌面」`%USERPROFILE%\Desktop` 与「公共桌面」`C:\Users\Public\Desktop`。OneDrive 重定向的桌面路径目前不在扫描范围内。

## 文件结构

```text
guiwei/
├─ 启动归位.lnk                推荐：资源管理器里双击，直接以普通用户权限启动
├─ 启动归位.ps1                备选：在普通 PowerShell 中用 -ExecutionPolicy Bypass 运行
├─ desktop.pyw                 桌面悬浮层：透明画布、自由拖动、盒子、菜单、文件变化监听
├─ app.pyw                     旧的窗口版界面（独立备用；桌面层的弹窗已改为原生可缩放控件）
├─ core.py                     扫描桌面、盒子/自由坐标状态、撤销、持久化
├─ assets/                     应用图标、引导插画
├─ tools/                      图标提取脚本与素材生成脚本
├─ runtime/python/             内置 Python 3.12 运行时（Tkinter + Pillow）
├─ data/                       正式数据：state.json、desktop.json、icons/
└─ tests/                      核心测试、窗口版测试、桌面层隐藏窗口测试
```

## 开发与验证

```powershell
.\runtime\python\python.exe -m unittest discover -s .\tests -p "test_core.py" -v
.\runtime\python\python.exe -m unittest discover -s .\tests -p "test_ui_smoke.py" -v
.\runtime\python\python.exe -m unittest discover -s .\tests -p "test_desktop_smoke.py" -v

# 用隔离数据副本打开桌面悬浮层（不改正式数据；不切换系统桌面图标）
.\runtime\python\python.exe .\desktop.pyw --data-dir .\tests\overlay-data --no-hide-icons
```

最近验证：核心测试 10 项、旧窗口逻辑测试 11 项、桌面层隐藏窗口测试 7 项全部通过。已实机启动桌面悬浮层：透明窗口位置 0,0、尺寸 1707×1019（工作区）、置顶「归」印按钮正常、布局文件生成且无错误日志；因自动化会话受沙箱限制，桌面图标自动隐藏需在主人正常启动时生效（脚本已带窗口消息、视图窗口隐藏与注册表通知三重路径）。
