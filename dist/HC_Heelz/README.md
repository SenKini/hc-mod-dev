# HC_Heelz · HoneyCome 高跟鞋插件

让 HC 角色穿高跟鞋时脚部随鞋跟抬起，并在换鞋 / 脱鞋后恢复原版站姿。

- 游戏：HoneyCome v2.0.7（Unity 2021.3.14f1 / IL2CPP / BepInEx 6）
- 插件：`HC_Heelz.dll`（net6.0，BepInEx 6 IL2CPP）
- 内置预设：`o_shoes_pumps00`（原版「簡約浅口鞋」，列表 ID 9，2014 顶点）

## 安装

把本目录下的 `BepInEx` 文件夹整个覆盖到游戏根目录：

```
HoneyCome/
  BepInEx/
    plugins/
      SwdzHighheels/
        HC_Heelz.dll
        config/
          o_shoes_pumps00_2014.json
```

游戏已带 BepInEx 6.0.0-be.697 与 Il2CppInterop 1.4.6，无需另外安装依赖。
启动后 `BepInEx/LogOutput.log` 里应出现：

```
[Info   :Swdz Highheels] Swdz Highheels 0.1.0 Loaded.
```

## 使用

1. 进入捏人界面或游戏，给角色穿上带跟的鞋（内置预设对应「簡約浅口鞋」）。
2. 按 `H` 打开插件窗口。
3. 打开 `Edit Mode`，调 `Height`（鞋跟高度，米）、`Ankle`（脚踝角度）、`Toe`（脚趾角度）。
4. 点 `Save Config`，当前鞋子的参数写入 `config/<渲染器名>_<顶点数>.json`。
5. 关掉 `Edit Mode`。效果由已保存的预设驱动，换角色/重进游戏后仍然生效。
6. 换别的鞋或脱鞋（选「无」）后，脚部自动回到原版状态。

内置预设参数：`height = 0.05`、`angle = 25`、`toe = 15`。不同鞋型需要不同角度，按实际鞋跟调。

## 给新鞋做预设

穿新鞋 → `H` → 开 `Edit Mode` → 调三个滑块直到鞋底/鞋跟贴地 → `Save Config`。
预设按「鞋子渲染器名 + 顶点数」匹配；换鞋 mod 后如果模型名变了，需要重新保存一次。

## 配置文件

`BepInEx/plugins/SwdzHighheels/config/` 下每个 JSON 对应一双鞋：

```json
{
  "id": 9,
  "shoeName": "o_shoes_pumps00",
  "matchName": "o_shoes_pumps00",
  "vertCount": 2014,
  "height": 0.05,
  "angle": 25,
  "toe": 15
}
```

`height` 抬高角色根骨 `cf_n_height`；`angle` 旋转 `cf_j_foot_L/R`；`toe` 旋转 `cf_j_toes_L/R`。

## 注意

- 平底鞋不要套用高跟鞋预设，否则鞋会插进地面或脚背折起。
- 角度过大时脚尖会穿地/角色看起来漂浮，按鞋跟实际高度调 `height` 与 `angle`。
- 本插件基于 **Swdz HighHeels** 源码构建；上游仓库未声明许可证，本构建仅供个人使用，请勿再分发。
- 只改运行时骨骼，不修改游戏资源包，不写入角色卡。预设保存在本地 config 目录，换机器需一并复制。

## 实测读数

插件实机验收的逐项读数（复跑方式见 `docs/parts/28-运行时-骨骼补偿插件.md` §5）。

| 项 | 读数 |
| --- | --- |
| 头顶高度（实机，内置预设 `o_shoes_pumps00`） | 穿预设时窗口显示 `Height: 1.555`；换鞋/脱鞋后回 `1.505`；差值 `0.050 m` = 预设 `height`；插件显示值含 `0.18 m` 偏移 |
| 骨骼查找日志（首帧定位） | `[Heelz] FindBones root=chaF_00 children=2 all=977 ... init=True` |
