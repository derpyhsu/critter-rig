# critter-rig

**自動幫魚、鰻、蛇、蟲、蜘蛛、昆蟲、螃蟹綁骨和做動畫，新動作用一句話描述就能產生。**

Mixamo 只處理人形角色，critter-rig 處理只有一條脊椎的生物，以及蜘蛛這類多腳生物。丟一個模型進去，它會找出頭、尾、上方和鰭，建骨架、算權重、套上一組動畫，輸出任何引擎都能讀的 `.glb`。動作是短短的 JSON 檔，所以 AI agent（或你自己）寫一句「被打到往後縮，彈回來時尾巴甩兩下」，就能得到一段通過檢查的動畫。

> **狀態：v0.2。** 一般 Python 就能跑，不用裝套件。已用真實的 CC0 掃描模型實測：草河豚、釣魚蛛、高腳蜘蛛、獨角仙、澤蟹、鞭蠍、大螳螂、蚱蜢、蜈蚣，內建的每段多腳動畫在每一隻上都通過檢查。還很年輕，難免有粗糙的地方。

技術實現說明（含圖解）：[`docs/how-it-works.md`](docs/how-it-works.md) · [English](README.md)

## 示範

真實的 CC0 掃描模型，由 critter-rig 自動綁骨、做動畫，沒有手動修改，用 Blender 算圖。每段動作都是從一句話產生的（原句留在動作檔的 `description`）。

| | | |
|---|---|---|
| ![walk](docs/media/walk.gif) | ![dance](docs/media/dance.gif) | ![play dead](docs/media/play_dead.gif) |
| 釣魚蛛：內建 `walk` | 「八隻腳踩在地上，跟著音樂搖擺」 | 「戲劇化地裝死」 |
| ![beetle disco](docs/media/beetle_disco.gif) | ![huntsman exercise](docs/media/huntsman_exercise.gif) | ![crab tantrum](docs/media/crab_tantrum.gif) |
| 獨角仙：「跳迪斯可，手指向天」 | 高腳蜘蛛：「做早操、開合跳」 | 澤蟹：「想往前走卻一直橫著走，氣到揮螯」 |
| ![centipede walk](docs/media/centipede_walk.gif) | ![mantis dance](docs/media/mantis_dance.gif) | ![grasshopper jump](docs/media/grasshopper_jump.gif) |
| 蜈蚣，39 隻腳：內建 `walk`（身體像蛇一樣扭） | 大螳螂：「輕盈地跳舞，隨著音樂搖擺」 | 蚱蜢：「蹲低蓄力，後腳一蹬往前上方跳，空中後腳伸直，落地緩衝」 |

模型：Sketchfab 上 [ffish.asia / floraZia.com](https://sketchfab.com/ffishAsia-and-floraZia) 的 CC0 掃描，減面到約 1.5 萬頂點。模型檔不在本 repo 裡。

## 會得到什麼

```
model.glb ──▶ 標記點 ──▶ 骨架 ──▶ 權重 ──▶ 動畫 ──▶ 檢查 ──▶ out/model.glb
            （頭、尾、上方、（依骨頭   （預覽用，  （JSON    （循環接得上、
              鰭，附信心值）  預算）     依距離）    動作檔）   關節角度、匯出讀回）
```

- **標記點附信心值**：沒把握的標紅，你只要修那一點，不用整隻手動綁。蟲兩端長得一樣，會直接標紅請你確認，不硬猜。
- **所有生物共用一套骨架範本**：動作用身體位置（`u`：0 頭、1 尾）指定，不靠骨頭名稱，同一份動作套在 6 根骨頭的沙丁魚和 20 根骨頭的鰻魚上都成立。
- **動作是資料**：9 種基本動作（`wave` 波動、`fin_flutter` 拍鰭、`translate` 位移、`rotate` 旋轉、`scale` 縮放、`shake` 抖動、`curl` 捲曲、`roll` 翻滾、`bulge` 局部膨脹）組合成 JSON；多腳生物另有 `gait` 步態、`body_bob` 身體起伏、`reach` 伸腳、`leg_curl` 縮腳、`knee_turn` 膝蓋轉向。同一份檔案每次產生的動畫完全一樣。
- **腳會踩住地面**：2 骨 IK 直接烘成一般的關鍵影格，身體起伏、轉向、被打時腳都不會滑。步伐、轉向和抬起的腳會依每條腿能伸多遠自動調整；模型裡腳是直的（像獨角仙），腳掌會站靠內一點，讓膝蓋能彎。
- **每段動畫都檢查**：循環接縫、關節角度上限、整體位移規則、關鍵影格精簡誤差、縮放有沒有傳到後面的骨頭、匯出檔讀回比對。多腳生物另外檢查腳底打滑、腳和膝蓋穿地、腳伸不到、膝蓋翻面、腿打結。骨架也檢查：骨頭預算、每頂點骨頭數、相鄰頂點權重有沒有突然換骨頭（鰭根皺摺）。
- **多腳、舉著的肢、尾巴**：蜈蚣二十來對腳用波浪步伐走，身體同時像蛇一樣從頭到尾扭出 S 形；螳螂的鐮刀手、鞭蠍的螯會被認成「舉著的肢」，不踩地；觸角、鞭狀尾、拖在後面的尾腳依長度和位置分開。
- **四腳動物**：狗、蜥蜴這類動物，會從形狀找出四隻踩地的腳、頭和尾巴；身體線從鼻子經過脖子、背一路到尾巴尖，每條腳照模型原本的方向彎（前腳肘往後、後腳膝往前）。新增步法 `walk4`（一隻一隻走）和 `gallop`（奔跑）；頭在咬、在看的時候，身體保持不動。見 [`docs/spec-quadruped.md`](docs/spec-quadruped.md)。
- **任何形狀都有保底**：史萊姆、蘑菇、盆栽、章魚這類「不是長身體、也不是多腳」的形狀，會從形狀本身找出主幹和分支（每條觸手、每片葉子各一條骨鏈），套上通用動作（`idle`、`happy`、`hop`、`hit`、`death`…）。用 `limbs` 或 `limb_01`… 指定分支；`wave` 加了 `stagger`，分支會一條接一條地擺。見 [`docs/spec-generic.md`](docs/spec-generic.md)。
- **為真實掃描模型設計**：會丟掉色卡等離開主體的零件；頭尾方向看腳的左右對稱決定（螃蟹比較寬）；角不會被當成腳；被身體擋住或腳貼腳的地方，會從露出的一截把腳補回來。所有猜測都寫在報表裡。
- **效能設定**：`mobile_low`、`mobile`、`hero` 決定骨頭上限、每個頂點受幾根骨頭影響、關鍵影格精度；骨架會自動縮到預算內，並說明刪了什麼。
- **預覽頁**：three.js 播放、標記點、每段動畫的檢查結果，一鍵下載 MP4。

## 快速開始

只要 Python 3（測過 3.12 和 Blender 5.3 內建的 3.13），不用裝任何套件。

```
git clone https://github.com/derpyhsu/critter-rig.git
cd critter-rig
python -m critter_rig preview --kind fish --clips presets/clips examples/clips
python -m http.server 8765
```

打開 <http://127.0.0.1:8765/viewer/>，選一段動畫播放。內建測試生物：`fish`、`fish_nodorsal`、`eel`、`snake`、`worm`，以及多腳的 `spider`、`spider_long`、`insect`、`crab`（[`presets/legged/`](presets/legged) 有 9 段：待機、走、跑、左右轉、受擊、死亡、出生、攻擊），見 [`docs/spec-v0.2-legs.md`](docs/spec-v0.2-legs.md)。

用自己的模型：

```
python -m critter_rig preview path/to/fish.glb
python -m critter_rig preview path/to/fish.glb --up y            # 結果側躺時加這個
python -m critter_rig preview path/to/fish.glb --profile mobile_low
python -m critter_rig preview path/to/spider.glb                  # 會自動找出腿（--body auto）
```

輸出 `out/<name>.glb`、`out/<name>.report.json`（檢查結果與說明）、`out/<name>.creature.json`（標記點）。標記點標紅時，改 `creature.json` 裡的位置，再加 `--creature out/<name>.creature.json` 重跑。

## 做新動作

一段動畫是一串軌道。內建的游泳：

```json
{
  "name": "swim",
  "fps": 30,
  "frames": 30,
  "loop": true,
  "tracks": [
    { "op": "wave", "axis": "yaw", "amp": 14, "cycles": 1, "wavelength": 1.1,
      "amp_profile": { "type": "power", "p": 1.6, "min": 0.15 } },
    { "op": "fin_flutter", "target": "fins", "amp": 18, "cycles": 2 }
  ]
}
```

```
python -m critter_rig validate my_clip.json                  # 檢查規則
python -m critter_rig retime my_clip.json 1.5                # 慢 50%，動作形狀不變
python -m critter_rig preview --kind fish --clips presets/clips my_clips/
```

所有參數都在 [`schema/motion.schema.json`](schema/motion.schema.json)，編輯器會依 `"$schema"` 自動提示。

### 搭配 AI agent

[`skill/critter-rig/SKILL.md`](skill/critter-rig/SKILL.md) 告訴 Claude Code 這類 agent 怎麼把需求變成動作：只寫 JSON、先驗證再產生、修改時給差異、標記點沒把握或沒有對應的基本動作時先問人。[`examples/clips/`](examples/clips) 裡的動作都是這樣做的，原始需求留在 `description`：

| 動畫 | 需求 |
|---|---|
| `hit_recoil_whip` | 被擊中時往後縮，彈回來時尾巴甩兩下 |
| `torpedo_spin_dash` | 像旋轉魚雷一樣往前衝刺 |
| `puffer_inflate` | 像河豚一樣鼓起肚子，撐一下再消下去 |
| `swallow_bulge` | 吞下東西，一個鼓包從頭滑到尾 |
| `standing_tango` | 站起來跳探戈 |
| `situps` | 翻肚做五下仰臥起坐，最後一下很吃力 |
| `breakdance_headspin` | 倒立用頭轉三圈，最後擺定格姿勢 |

8 句需求、8 隻掃描模型的實測紀錄（哪裡壞、怎麼修）：[`docs/prompt-trials.md`](docs/prompt-trials.md)。

## 效能

| 設定 | 骨頭上限 | 每頂點骨頭數 | 關鍵影格容差 | 適用 |
|---|---|---|---|---|
| `mobile_low` | 10 | 2 | 0.6° | 魚群、同畫面大量 |
| `mobile`（預設） | 16 | 4 | 0.25° | 一般角色 |
| `hero` | 32 | 4 | 0.1° | Boss、特寫 |

可用 `--max-bones`、`--max-influences`、`--fin-bones` 個別調整。預算不夠時依序：每片鰭縮成 1 根 → 背鰭、腹鰭併進脊椎 → 脊椎減節，每一步都寫在報告裡。骨頭數只是效能的一部分，頂點數、每頂點骨頭數、同畫面隻數、引擎有沒有用 GPU 算蒙皮，通常影響更大。

## 限制

- 支援單一脊椎，或有腳的身體：從 2–5 對（蜘蛛、昆蟲、蟹）到蜈蚣的 20 對左右。還不支援四足脊椎動物、翅膀、嘴巴（「咬」需要嘴巴骨頭）。
- 多腳動畫假設地面是平的；IK 已經烘進動畫裡。
- 權重是依距離算的預覽版，看動作夠用；正式權重應由 Blender 計算（規劃中）。
- 很小的鰭（如細長的腹鰭）可能抓不到，要在 `creature.json` 補上。
- 只吃未壓縮的 `.glb` 和 `.obj`；`.fbx` 請先用 Blender 轉檔。掃描模型請先減面到約 1.5 萬頂點（Blender：Merge by Distance，再用 Decimate）。
- Blender 4.2 以後匯入時請勾 **Bones → Disable Bone Shape**，不然每根骨頭都會畫成球。
- 整體旋轉的支點在身體中心，以頭或尾為支點的旋轉只是近似。

## Blender

程式是純 Python，可以直接在 Blender 內建的 Python 跑：

```
blender -b --python-expr "import sys; sys.path.insert(0, '.'); from critter_rig.cli import main; sys.exit(main(['preview', '--kind', 'fish']))"
blender -b --factory-startup --python tools/blender_check.py -- out/fish.glb
```

[`docs/blender-smoke-test.md`](docs/blender-smoke-test.md) 是驗收清單和歷次結果。Blender 面板（拖標記點、套用動畫）規劃中。

## 目錄

```
critter_rig/core/       動作規格：schema、基本動作（一個一檔）、曲線、評估、關鍵影格精簡
critter_rig/geometry/   模型分析、測試生物、骨架、預覽權重
critter_rig/io/         .glb 讀寫、.obj 讀取
critter_rig/pose.py     姿勢與 glTF 軌道（含不會傳到子骨頭的縮放）
critter_rig/checks.py   動畫與骨架檢查
presets/clips/          8 段內建動畫          examples/clips/   用 prompt 做的動畫
presets/legged/         9 段多腳動畫          examples/legged/  用 prompt 做的多腳動畫
viewer/                 three.js 預覽頁       tools/            Blender 檢查腳本
tests/                  python -m unittest discover -s tests -t .
SPEC.md                 完整設計規格
```

## 參與

歡迎開 issue、提想法，尤其是會讓它壞掉的真實模型（CC0 或你自己的）。新增基本動作請看 skill 檔的「Ask the user when」：在 `critter_rig/core/ops/` 加一個檔案、加循環測試，再跑 `python -m critter_rig schema`。

## 授權

[GPL-3.0](LICENSE)，與 Blender 同一系列，所以程式可以當 Blender 外掛使用。用 critter-rig 做出來的動畫和模型歸你所有；授權規範的是工具本身的程式碼，不是產出。
