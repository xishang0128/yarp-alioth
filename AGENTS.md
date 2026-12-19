# 本地 Codex 接手说明

任务是适配标准版 Redmi K40（alioth）的 YARP 诊断环境。先读 README.md、BoardConfig.mk、ci/build.sh 和 .github/workflows/build.yml。不得把工程状态描述成已可救砖。设备实测记录仅留在被忽略的 local/ 下。

## 先处理工程

1. 在仓库根目录检查 Git 状态、当前提交、远端和 GitHub CLI 账号。用户只有约 70 GB 空闲。默认使用云端编译，本机不拉整套 AOSP。普通本地检查用 `bash -n ci/build.sh` 和 `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v`。临时工作放在 `/tmp`，联网预检用 `bash ci/build.sh --check`，只同步七个固定项目。
2. 首次推送或触发有费用的工作流前确认用户授权和目标仓库。已有构建时先检查最新一轮是否成功，优先处理第一处失败，保留最小补丁。不要为跑通 CI 跳过校验、关闭签名检查、关闭 TLS 校验或修改手机安全设置。
3. 在同一提交的干净工作区下载工件，运行 `python3 tools/verify.py --artifact "$ART"`。配套 manifest-pinned.xml 和 diagnostic.patch 用于回归定位。任何不一致都停止实机流程。

## 真机前置条件

- 取得本次真机测试授权，明确是哪一台手机。连接多台时所有命令显式选序列号。不得把序列号、IMEI、密钥、原始日志或备份提交到 GitHub。核对设备外观型号和原 Android 上的 ro.product.device，再核对 bootloader 报告的 product。Recovery 中的 ro.product.device 可能只是编译时写入的值。
- 记录原 ROM、地区、版本、安全补丁、内核、活动槽、解锁状态和电量。确认无 OTA 合并，用户数据已有独立备份，电脑已准备匹配当前 ROM 的可恢复启动文件，用户能用实体按键回到 bootloader，电脑能稳定识别它。确认处于 bootloader fastboot，不能把 fastbootd 当成等价环境。未知、机型不符、锁定或回退链不清楚都先停。
- 第一轮仅在用户授权后考虑临时 RAM 启动。先确认该 bootloader 和当前固件支持这一方式。拒绝、黑屏、循环重启或 USB 消失就停止重试，尝试按已验证的物理按键路径回到原系统。不得自动回退成写入分区。Recovery 自身可能更新启动控制信息或日志。无法进入 bootloader 的硬砖不属于本工程可处理范围。
- 本轮不执行 flash、erase、format、切槽、解锁、重锁、修改 vbmeta、清除数据、写 super、安装 ZIP、解密或修改分区表。不要在不确定时用另一槽位试错。

## 已启动诊断版后的只读采样

先人工确认 UI 和设备身份，再用明确的 ADB 序列号和启动前记录的原槽位（a 或 b）。以下脚本不会负责启动手机。

```bash
mkdir -p local
python3 tools/probe.py --serial "${SERIAL:?}" --expected-slot "${ORIGINAL_SLOT:?}" >local/probe.json
```

要求 ADB 状态 recovery、项目及运行时就绪标记、alioth 属性和匹配的原槽位。身份检查失败、挂载状态未知或受保护目录已挂载时停止。非零退出、非空 `issues` 或读数为 null 均不能视为通过。未授权的 ADB、缺少标记或错误状态均不得自动绕过。

| 顺序 | 通过条件 | 不通过时先查 |
| --- | --- | --- |
| 1 | 亮屏，启动进入 GUI2，留意旋转、色彩、打孔遮挡、简中字体 | boot header、vendor_boot 兼容、面板和 minui |
| 2 | ADB 稳定，插拔一次能重连，内核和原槽位符合预期 | ConfigFS、UDC、init.rc、主机 USB 权限 |
| 3 | 四角触控、返回、滑动、亮度、息屏恢复正常 | input 设备、误过滤、背光路径 |
| 4 | 六个启动分区节点符合原机布局，核对没有意外挂载 /data 或 /metadata，核查危险入口是否被隐藏 | slotselect、twrp.flags、附加 fstab、日志 |
| 5 | 未执行任何刷写或切槽，按已验证的退出流程正常回到原系统，数据和活动槽无异常 | 停止后续操作，保留脱敏错误与重现条件 |

记录本次 Git SHA、ROM 版本、镜像 SHA-256、启动耗时、五项结果与失败阶段。按单变量修改，每轮重新跑云端验证。首轮通过后仍需另行设计并验证实际恢复流程，才可进入 Denial 新内核测试。不要把当前工程作为唯一救援路径。
