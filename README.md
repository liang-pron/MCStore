# MCStore：把文件存进 Minecraft 方块

通过方块种类、朝向和台阶类型编码文件，在 Minecraft Java 26.3 单人世界中生成，并从实际方块还原文件。文件内容保存在方块中，取回时通过 SHA-256 校验。

当前 Fabric 模组版本为 **0.3.0**：新存入使用 **1024 种无方块实体状态**，不使用雕纹书架。保留旧256/512/2048编码文件的取回。

## 下载与使用

- [模组 JAR](downloads/mcstore-fabric-0.3.0+mc26.3.jar)
- [模组与使用说明打包下载](downloads/MCStore-Fabric-0.3.0-Java26.3.zip)
- [完整使用说明](fabric-mod/README.md)

需要 Minecraft Java **26.3**、Java **25**、Fabric Loader **0.20.1+** 和面向26.3的 Fabric API **0.167.0+26.3**。把本模组和 Fabric API 放到当前游戏版本的 `mods` 文件夹，移出旧版 MCStore JAR，再启动游戏。

进入单人主世界后：

1. 按 **M** 打开半透明面板，按键可在游戏按键绑定中修改。
2. 选择文件，查看大小、生成位置和覆盖范围，再确认存入。存入需要创造模式，**会覆盖范围内的原有方块**。
3. 在文件列表点击“取回”，校验后写出文件，并显示完整路径。
4. 在“设置”中选择取回目录，或切换流畅／高速／极速三档传输速度。设置会在重启后保留。

默认取回目录为当前游戏目录的 `mcstore/exports`。已有同名文件不会被覆盖。一个存档可存多份文件。

## 编码与范围

- 新格式：容器v5，`stable1024-v1`，**10位/方块**，每16×16×16单元携带5120字节，包含文件头和补位。
- 1024个状态来自394种普通方块。新编码表在游戏中再次检查，拒绝使用带方块实体的方块。
- 自动尝试无损压缩，仅在体积更小时采用；源文件最大64MiB，压缩后最大16MiB。
- 按区块连续读写并滚动预加载；大型文件仍需大量方块、CPU和磁盘空间，实际速度取决于环境。
- 仅支持单人主世界。离开世界会取消未完成任务，已经放置的方块保留，暂不支持断点续传。
- 旧2048区域可能仍有雕纹书架；更新模组不会迁移或删除旧区域。不要直接拆除旧编码方块。

## 仓库内容

| 路径 | 内容 |
| --- | --- |
| `fabric-mod/src/main` | Fabric模组源码、中文/英文按键名称、冻结编码表 |
| `fabric-mod/src/test` | Java格式与真实游戏引擎测试 |
| `mcstore` | Python容器、NBT、区块读取、数据包工具和旧窗口界面 |
| `tests` | Python测试及独立存档生成器 |
| `scripts` | 可选的官方服务端引擎验证脚本 |
| `downloads` | 当前模组成品和使用说明 |
| `docs` | 验证摘要与原Python工具说明 |

不包含 Minecraft/Fabric 的第三方游戏文件、个人游戏存档、测试世界、本机配置或账号数据。运行模组不需要 Python；从源码构建时需要 Python。

## 从源码构建

先在自己的启动器中安装上述游戏版本、Fabric和Fabric API。构建脚本支持标准Fabric继承版本和隔离启动器的平铺版本，使用本机安装的依赖，不需要额外下载Gradle。需要 Python **3.10+** 和包含 `jdk.compiler` 模块的 Java **25**。

在仓库根目录执行，按自己的安装位置修改参数：

```powershell
python -X utf8 fabric-mod/build.py --minecraft "C:/Games/Minecraft/.minecraft" --version "Fabric26.3" --java "C:/Java/jdk-25/bin/java.exe" --test
```

`--version` 是 `versions` 下实际的版本目录名。输出为 `fabric-mod/dist/mcstore-fabric-0.3.0+mc26.3.jar`。Windows标准安装可省略 `--minecraft`；`--java` 默认查找标准Minecraft运行时目录，找不到时请显式指定。

## 验证

```powershell
python -X utf8 -m unittest discover -s tests -q
python -X utf8 fabric-mod/test_engine.py
```

第二条命令需要先运行带 `--test` 的构建。它使用构建记录的游戏类路径，在新的 `.build` 子目录创建独立 GameTest 世界，不打开正常存档。测试包括新格式零方块实体、v1至v5文件往返、损坏拒绝、同名保护、取消清理和独立Python区块解码。

[验证摘要](docs/validation.md)说明已验证的范围和限制。39项Python测试（含2项构建配置识别测试）和格式/真实存档测试通过；尚未覆盖所有地形、第三方模组、长期世界演化或各种硬件条件。

原Python数据包工具的入口为 `python -m mcstore`，窗口入口也可使用 `启动工具.pyw`；详见[旧工具说明](docs/python-tool.md)。
