# docs 索引

## 入口

| 需求 | 去哪 |
| --- | --- |
| 环境、`tools/` 地图、常用命令 | [common/01](common/01-环境与工具链.md) |
| 路线判定与基线冻结 | [common/02](common/02-路线判定与基线对齐.md) |
| 整形算子选型 | [common/03](common/03-拟合与整形算子.md) |
| 贴皮件与残件补全 | [common/04](common/04-贴皮与残件补全通则.md) |
| 浮空件边缘 | [common/05](common/05-浮空件与边缘贴合.md) |
| 包门禁、失败模式、裂缝/接缝口径 | [common/06](common/06-验证与门禁.md) |
| 跨部位纪律 | [common/08](common/08-通用规律与反模式.md) |
| 容器键、可见性、文件桥、角色卡 | [common/11](common/11-容器一致性与运行时验收.md) |
| 制作期前置门禁 | [common/13](common/13-制作期缺陷预防与交付一致性.md) |
| 四域读数与判决权 | [common/14](common/14-四域验收仪器.md) |
| 离线预检与诊断 | [preview/12](preview/12-离线预览器.md) |
| 游戏内实拍与最终验收（`live round` / `checklist` / `verify` / `gate waive`） | [preview/13](preview/13-桥接API.md)（§14） |
| 制作某部位件 | `parts/` 对应篇 |

## 通用主干

各 `parts/` 篇 §2 按此顺序展开（子节号各篇不同，以该篇目录为准）：

```
0 路线判定（hardmod / zipmod / softmod）        common/02
1 取证与选模板
2 源件解剖（连通块 / 槽位 / 材质 / 边界环）
3 定标：一次相似变换 s·A+t 并冻结基线           common/02
4 整形 / 贴皮 / 浮空边缘修复                    common/03、04、05
5 贴图与 UV
6 绑定（权重 / 挂点局部坐标 / 借骨链）
7 打包（身份链：CAB / AB 名 / 容器 / PPtr）     common/08 §7
8 列表行与缩略图
9 验收：离线门禁 → 游戏内实拍（最终出口）         common/06、preview/*
```

## 部位

| 篇 | 部位 | 类别 / 槽位 | 蒙皮 |
| --- | --- | --- | --- |
| [parts/21](parts/21-服装-上衣与下装.md) | 上衣、下装、连衣裙 | `co_top` / `co_bot`，39 列 | 蒙皮（含裙骨） |
| [parts/22](parts/22-手部-手套与袖口.md) | 手套、半指、腕带、袖口、指环 | `co_gloves`，25 列 | 蒙皮 |
| [parts/23](parts/23-腿部-袜子.md) | 袜、连裤袜、腿套 | `co_socks`，39 列 | 蒙皮 |
| [parts/24](parts/24-足部-鞋与高跟.md) | 平底鞋、高跟、靴 | `co_shoes`，25 列、8 骨 | 蒙皮（模板骨） |
| [parts/25](parts/25-头部-头发.md) | 前发、后发、整装发片 | `bo_hair_f` / `bo_hair_b` | 物理链骨 |
| [parts/26](parts/26-头部-面部与头.md) | 整头替换、脸与表情 | `bo_head` | root 权重 + 表情通道 |
| [parts/26C](parts/26C-面部-路线定案与整头合并.md) | 整头合并 + 口内件源重建 | `bo_head` | 自带网格 + 蒙皮搬运 |
| [parts/27](parts/27-挂点-饰品与配饰.md) | 面具、发带、帽、颈饰、腰饰、后裙 | `ao_*`，15 列 | 刚性为主，可借物理骨链 |
| [parts/28](parts/28-运行时-骨骼补偿插件.md) | 按件持久化的骨骼补偿 | BepInEx 插件 | — |

命令在仓库根执行；`$py` / `$HC` 约定见 [common/01](common/01-环境与工具链.md) §2；门禁三档与退出码见 [common/06](common/06-验证与门禁.md) §5。
