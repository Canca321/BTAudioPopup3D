# BTAudioPopup3D

Windows 桌面多协议蓝牙耳机 3D 开盖动画弹窗软件（纯独立运行，无需安装第三方蓝牙驱动或外部代理服务）。

当蓝牙耳机连接电脑或近距离开盖时，自动在桌面弹出不抢焦点的 3D / 自定义动画卡片，实时显示左耳、右耳与充电盒电量，并支持降噪模式切换、多副不同品牌耳机自动共存与主题定制。

---

## 核心特性

- **0 ms 内核级连接感知（PnP / 休眠安全）**
  - 通过 `ctypes` 直接挂接 Windows `bthport.sys` 内核射频句柄，监听 `GUID_BLUETOOTH_HCI_EVENT` 与 `L2CAP` 实时链路事件，跳过高层 WinRT 2–5 秒防抖延迟。
  - 完整监听 `GUID_BTHPORT_DEVICE_INTERFACE`、`DBT_DEVICEQUERYREMOVE`、`DBT_DEVICEREMOVECOMPLETE` 与系统休眠 `WM_POWERBROADCAST`（`PBT_APMSUSPEND` / `PBT_APMRESUMEAUTOMATIC`），在驱动卸载、更新或休眠时毫秒级释放射频句柄并在恢复后自动重挂，不阻塞系统 `bthserv` 服务。
- **三路多协议电量感知与自动优先级仲裁**
  1. **华为 FreeBuds 原生 RFCOMM SPP 直连**（`huawei_spp.py`）：内置 `0x5A` 帧与 CRC-16/XMODEM 校验，直读左耳 / 右耳 / 充电盒电量及独立充电状态、佩戴检测、固件版本、多主机双连列表，支持**降噪 / 关闭 / 透传**一键切换与状态回验；建连异常时按 `0.6s → 30s` 阶梯退避。
  2. **小米 / Redmi BLE 快连协议**（`xiaomi_ble.py`）：被动扫描模式（`PASSIVE`，不抢占 2.4 GHz 经典蓝牙信道），解析 24 字节 `0xFD2D` 服务数据与 `0x038F` 厂商字段，内置 60 款型号映射表与分耳 / 充电盒电量解码。
  3. **Windows 系统通用蓝牙电量兜底**（`windows_battery.py`）：通过原生 `setupapi.dll` 查询 `DEVPKEY_Bluetooth_Battery`（约 4 ms），任意品牌蓝牙耳机均可显示总电量。
- **多耳机自动共存 & 防误触**
  - 按蓝牙主设备类 `ClassOfDevice == AUDIO_VIDEO (4)` 自动屏蔽手机与无关外设；屏蔽未绑定的匿名厂商广播与常驻待机心跳包，避免合盖或邻近手机误弹。
  - 支持在 BLE 雷达中手动绑定指定耳机特征，防止宿舍 / 办公室同款耳机互相触发。
- **高帧率 3D 与全铺自定义动画卡片**
  - 原生 Win32 分层不抢焦点窗口（`WS_EX_LAYERED` + `WS_EX_TOOLWINDOW` + `SW_SHOWNOACTIVATE`）与 GDI 圆角裁剪，配合 1 ms 定时器精度与视频第 0 帧原地预热，实测唤醒约 16 ms。
  - 内置 Three.js 3D 可旋转耳机盒模型、6 套深浅主题与 3D 机身材质，支持导入 12 MB 以内 MP4 / WebM / GIF / WebP 全铺卡片动画（含二进制文件头魔数校验与单帧取景裁切）以及信息分步淡入时间轴。

---

## 快速使用

### 方式一：直接下载绿色便携版（推荐）
1. 前往右侧 **[Releases](../../releases)** 下载最新 `FreeBudsPopup3D-win64-portable.zip`。
2. 将压缩包完整解压到本地目录（保持 `FreeBudsPopup3D.exe` 与 `_internal/` 同级）。
3. 双击 `FreeBudsPopup3D.exe` 运行，托盘会出现蓝色图标；右键托盘可打开设置、预览弹窗或开启开机静默自启（`--silent`）。

### 方式二：从源码运行与打包

环境要求：Windows 10 (1809+) / Windows 11 64 位，Python 3.10+，Microsoft Edge WebView2 Runtime。

```powershell
# 1. 安装依赖
pip install -r requirements.txt

# 2. 运行单元测试
python -m unittest discover -s tests -v

# 3. 直接源码启动
python app.py

# 4. 打包独立便携版（生成到 dist/FreeBudsPopup3D/）
pyinstaller --noconfirm --clean FreeBudsPopup3D.spec
```

---

## 项目结构

```text
├── app.py                  # 主入口、单实例互斥、本地回环 HTTP 服务、托盘与 JS 桥接
├── bth_hci_watcher.py      # bthport.sys 内核 HCI/L2CAP 监听与 PnP/休眠句柄安全管理
├── device_monitor.py       # 多协议调度中心、多耳机共存、防误触过滤与三路电量仲裁
├── huawei_spp.py           # 华为 FreeBuds RFCOMM SPP 0x5A 帧协议与 CRC-16/XMODEM
├── xiaomi_ble.py           # 小米 BLE 0xFD2D/0x038F 快连广播解析与 60 型号表
├── windows_battery.py      # Windows SetupAPI DEVPKEY_Bluetooth_Battery 通用电量查询
├── win32_window.py         # Win32 分层置顶不抢焦点圆角窗口与 1ms 动画插值
├── motion.py               # 5 套进出窗口缓动曲线（spring / glide / side / fade / instant）
├── config_manager.py       # 主题/外观预设、.tmp 原子写盘与开机自启管理
├── user_media.py           # 本地 MP4/WebM/GIF/WebP 校验与安全回环读取
├── web/                    # WebView2 前端（弹窗、Three.js 3D 场景、六分页设置界面）
├── tests/                  # 多协议解析、共存过滤与 PnP 句柄安全单元测试
└── FreeBudsPopup3D.spec    # PyInstaller 打包配置
```

---

## 常用命令行参数

| 参数 | 说明 |
| --- | --- |
| *(无参数)* | 启动后台监听并弹出一次预览卡片 |
| `--silent` | 开机静默驻留托盘，不主动弹窗 |
| `--settings` | 打开设置窗口 |
| `--device` | 直接打开耳机详情与降噪控制页 |

---

## License

[MIT](LICENSE)
