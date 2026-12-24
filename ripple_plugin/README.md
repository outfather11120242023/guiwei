# 归位 · 音乐波纹插件

后台检测到声音持续播放时，从桌面底部正中向四角扩散波纹。仅当收纳盒为“液态玻璃”时工作。
纯 ctypes 实现（WASAPI 环回 + GDI+），不加依赖，不录音、不联网。

## 接入

1. 把整个 `ripple_plugin` 文件夹放到 `desktop.pyw` 旁边。
2. 在 `desktop.pyw` 的 `main()` 里，把 `DesktopApp(root, options)` 这一行换成：

```python
app = DesktopApp(root, options)
try:
    import ripple_plugin
    ripple_plugin.attach(app)
except Exception:
    app.core.log_error("波纹插件加载失败：\n" + traceback.format_exc())
```

3. 重启归位。用 `dist` 里的 exe 的话，需要重新打包。

卸载：删掉上面几行（保留 `DesktopApp(root, options)`）和这个文件夹。

## 验证

- 只看接线和画面：临时改成 `ripple_plugin.attach(app, demo=True)`，不放音乐也会出波纹。
- 只看声音采集：在归位目录里运行下面这行，同时放音乐，看电平和“音乐=True”。

```powershell
.\runtime\python\python.exe .\ripple_plugin\audio.py
```

- 插件日志在 `data\ripple.log`。

## 可选配置 `data\ripple.json`

不建也行，改完重启生效。

```json
{
  "intensity": 1.0,
  "life": 2.8,
  "wobble": 1.0,
  "glass_through": 0.55,
  "tint": [176, 214, 255],
  "fps": 30,
  "threshold_db": -55,
  "start_after": 1.5,
  "stop_after": 2.5,
  "pause_when_covered": true,
  "enabled": true
}
```

| 项 | 作用 |
|---|---|
| `intensity` | 波纹浓淡 |
| `life` | 一圈波纹扩散到四角的秒数 |
| `wobble` | 波纹起伏，0 为正圆 |
| `glass_through` | 透过玻璃盒子的可见度，0 为被盒子挡住 |
| `threshold_db` | 低于此音量视为静音 |
| `start_after` / `stop_after` | 持续出声多久开始、静音多久停止 |
| `fps` | 帧率，占 CPU 高时调到 20 |

## 已知限制

- 按“系统是否持续出声”判断，分不出音乐和视频、游戏声音。
- 只覆盖主显示器工作区（与归位画布一致）。
- 波纹窗口叠在画布上一层（鼠标穿透），所以盒内文字上会有淡淡的波纹。
