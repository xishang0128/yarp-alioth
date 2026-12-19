# YARP · Redmi K40 (alioth)

基于 Android 16 和 YARP GUI2，仅适配标准版 Redmi K40。支持触控、纯色、亮度测试、启动分区检查和 ADB 采样。

**尚未全量编译或真机验证，请勿刷入或用于救砖。** 不提供刷写、擦除、切槽或解密入口。

## 检查与构建

```bash
python3 -B -m unittest discover -s tests  # Python 3.11+
bash ci/build.sh --check  # 在 /tmp 预检 7 个固定仓库和硬件文件
```

[GitHub Actions](.github/workflows/build.yml) 在推送到 `main` 或手动触发时构建 `boot.img`。
在对应提交的干净工作区运行 `python3 tools/verify.py --artifact <工件解压目录>` 校验。

镜像依赖原槽位匹配的固件和 `vendor_boot`。请先阅读 [真机测试条件](AGENTS.md) 和 [来源与许可](NOTICE)。
