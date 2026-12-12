# P2-D-01 Bleak 环境准备报告（纯 Host）

> 状态：ENV_READY / PENDING_REVIEW
> 范围：仅主机侧 Python venv 与 bleak 依赖准备、导入/API 检查。
> 不打开串口、不扫描/连接 BLE、不发送设备命令、不改配置、不构建、不烧录。
> 本报告只关闭 D-01 的环境缺口，不授权 D-04..D-09、Pilot-2 或 Formal。

## 1. 结论

```text
D-01 BLEAK_ENV          = READY（venv 隔离，版本固定）
DEFAULT_PYTHON_BLEAK    = 仍 MISSING（未改系统 Python）
DEVICE_ACCESS           = NONE
D-04..D-09              = OPEN
```

默认 `python3` 仍不能导入 bleak，这是预期结果：本轮不修改系统环境，
真实 BLE 运行必须显式使用下述 venv 的 Python。

## 2. 环境位置

```text
venv        /home/tc/.venvs/iothub-bleak-d01
python      /home/tc/.venvs/iothub-bleak-d01/bin/python
Python      3.12.3
platform    Linux-7.0.0-44-generic-x86_64-with-glibc2.39
wheelhouse  /home/tc/.venvs/iothub-bleak-d01-wheels
```

venv 与 wheelhouse 位于仓库外，不进入 Git；仓库内已跟踪的
`.venv-bleak/` 未修改。

## 3. 固定版本

| 包 | 版本 | 来源 |
|---|---|---|
| bleak | 3.0.2 | `bleak-3.0.2-py3-none-any.whl` |
| dbus-fast | 5.2.0 | `dbus_fast-5.2.0-cp312-...manylinux...whl` |
| pyserial | 3.5 | `pyserial-3.5-py2.py3-none-any.whl` |

`requirements.lock`：

```text
bleak==3.0.2
dbus-fast==5.2.0
pyserial==3.5
```

wheel SHA256 见 `wheels.sha256`；三个 wheel 的 SHA256 已与 PyPI JSON
官方 digest 交叉核对，结果一致（`d01_pypi_check.log`）。安装使用本地
wheelhouse：

```bash
python3 -m venv /home/tc/.venvs/iothub-bleak-d01
/home/tc/.venvs/iothub-bleak-d01/bin/python -m pip install \
  --no-index --find-links /home/tc/.venvs/iothub-bleak-d01-wheels \
  bleak==3.0.2 pyserial==3.5
```

## 4. 验证结果

```text
pip check                    No broken requirements found.
bleak 3.0.2                  import OK
pyserial 3.5                 import OK
dbus-fast 5.2.0              metadata OK
p0_acceptance                import OK
BleakTransport               construct OK
```

API 检查（仅 `inspect`，未访问设备）：

```text
BleakClient(address, *, timeout=..., ...)         兼容 timeout=25
BleakClient.connect / start_notify / disconnect   存在
BleakScanner.discover(timeout=..., **kwargs)      兼容 service_uuids/return_adv
p0_acceptance.scan_filtered / choose_target       签名匹配
```

完整输出见 `d01_env.log`、`d01_api.log`、`d01_pypi_check.log`。

## 5. 未执行事项

- 未运行 `scan_filtered`、`scan_unfiltered`、`BleakClient.connect`；
- 未打开 `/dev/ttyUSB0`，未发送任何串口命令；
- 未调用 `bluetoothctl`，未扫描/连接任何 BLE 设备；
- 未读取设备启动日志，未核验 device_id/build_sha；
- 未构建、未烧录、未修改 BlueZ 配置。

## 6. 基线未变

```text
tools/ble_p0/p0_acceptance.py
3882a2e050c02ca8ec854915dd7aba528a689e23758f1d709d7bbd51bcaa4673

/etc/bluetooth/main.conf
9f2db017bcafe3dfcfef84a03a2945268f7079d652059770d9d6710028579d18

bluetooth.service = active
```

## 7. 当前状态

```text
P2_ADAPTER_A/B/C       = REVIEW_PASS
D-02 manifest          = REVIEW_PASS
D-03 Pilot runner      = REVIEW_PASS
P2_D_HOST1             = REVIEW_PASS

D-01 bleak             = ENV_READY / PENDING_REVIEW
D-04..D-09             = OPEN

P2_ADAPTER_D           = EXECUTION_CONDITIONS_NOT_READY
P2_PILOT               = NOT_AUTHORIZED
PILOT_THRESHOLD        = NOT_FROZEN
FORMAL                 = NOT_AUTHORIZED

DEVICE / SERIAL / BLE  = NOT_AUTHORIZED
BUILD / FLASH          = NOT_AUTHORIZED
```

## 8. 复现边界

复现 D-01 只应执行本文第 4 节的主机导入/API 检查；任何扫描、连接、串口
打开或设备命令都属于 D-04 及之后的独立设备授权，不在本报告范围内。
