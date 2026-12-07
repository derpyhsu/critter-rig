# critter-rig — MVP 規格書（v0.1 草案）

> 專案名稱：`critter-rig`（顯示名稱 Critter Rig）。
> 本文件只定義第一版（MVP）要做什麼、怎麼驗收；不含實作。

## 1. 一句話

匯入一隻「單一脊椎」生物的模型（魚、鰻、蛇、觸手），在 Blender 裡自動綁好骨架、產生一組遊戲用動作，並能用自然語言請 Claude 新增動作；輸出可直接進遊戲引擎、符合手機預算的 glTF／FBX。

概念上是「給非人形生物用的 Mixamo」，並且更自動：

| Mixamo | 本工具 |
|---|---|
| 上傳模型 | 在 Blender 匯入模型 |
| 使用者自己把標記點拉到下巴、手腕、手肘、膝蓋、胯下 | **自動猜出標記點**（頭尖、尾端、背部方向、脊椎控制點、各鰭的根與尖），附信心值；使用者只拖拉修正猜錯的 |
| 固定的人形骨架範本 | 固定的單脊椎骨架範本（§6.6） |
| 動作庫，任何角色都能直接套用 | 動作庫（clip JSON），任何一隻綁好的生物都能直接套用 |
| 網頁預覽、下載 | Blender 面板預覽、匯出 `.glb` |
| 只能從動作庫挑 | 另外可以用 prompt 請 Claude 新增動作 |

## 2. 定位

| 本工具 | 商用競品（Nira、Anything World、Meshy 等） |
|---|---|
| 開源，本地 Blender 執行，模型不上傳 | 雲端服務、付費、授權條件各異 |
| 動作由**可編輯的參數 JSON** 描述，同一輸入必得同一輸出 | 生成結果多為黑箱，不一定能重現 |
| 內建遊戲事件動作組與手機預算檢查 | 偏通用動畫 |
| agent 原生：無頭 CLI ＋ 給 Claude 用的 skill，可批次 | 多為網頁手動操作 |

## 3. 範圍

### 3.1 v0.1 要做

- 生物類型：單一脊椎鏈，可帶鰭（魚、鰻、蛇、海蛇、觸手、蟲）。
- 自動分析模型 → 自動放置標記點（附信心值）→ 使用者修正 → 自動綁骨 → 自動權重。
- 固定的骨架範本；同一份動作可套用到任何綁好的生物。
- 動作積木（op）與動作規格 JSON（motion spec）。
- 預設動作組：`swim`、`idle`、`turn_left`、`turn_right`、`dash`、`hit`、`death`、`spawn`。
- prompt → motion spec 的 agent 流程（Claude 只改參數）。
- 驗證、報表（含縮圖條）、glTF／FBX 匯出。
- 三種使用介面：最小的 Blender 面板、無頭 CLI、agent skill。三者呼叫同一套函式，不各自實作邏輯。

### 3.2 v0.1 不做

- 四足、多腳（蜘蛛、昆蟲）→ v2 以後。
- 人形。
- 雲端服務、帳號、付費功能。
- 生成模型或貼圖。
- 引擎端的最佳化（instancing、合批、GPU skinning、魚群 LOD）。
- 頂點動畫貼圖（VAT）等非骨架動畫輸出。
- 面板以外的完整 UI：動作曲線編輯器、時間軸工具、自訂 gizmo 等。v0.1 的面板只有 §13 列出的功能。

## 4. 使用情境

0. **像 Mixamo 一樣手動走一遍**：在 Blender 匯入一隻魚 → 面板按「分析」→ 標記點自動出現，信心低的以紅色標出 → 把錯的拖到正確位置 → 按「綁骨」→ 按「套用動作組」並在清單中逐一預覽 → 按「匯出」。
1. **批次**：美術把 30 隻魚的模型放進資料夾，執行一條指令。所有標記點都高於信心門檻的魚直接產出帶預設動作組的 `.glb`；有低信心標記點的魚列在報表中，等人在 Blender 裡修正後再重跑。
2. **對話新增動作**：使用者對 Claude 說「被擊中時往後縮，彈回來時尾巴甩兩下」，Claude 寫出一份 clip JSON，跑驗證與生成，必要時看縮圖條再調參數，最後交出新動作。
3. **調整既有動作**：「游動再慢一點、擺幅小一點」→ Claude 只改 `swim.json` 的數值並重跑。

## 5. 架構

```
            ┌─────────────────────────────┐
 prompt ──▶ │ Agent 層（Claude + skill）  │ 只產生／修改 JSON，不直接寫關鍵影格
            └──────────────┬──────────────┘
                           │ creature.json / clips/*.json
 ┌──────────────────┐  ┌───▼─────────────────────────┐
 │ Blender 面板     │  │ CLI（python -m critter_rig）│ 子指令：preview / analyze / validate / retime / schema
 │（互動、拖標記點）│  └───┬─────────────────────────┘
 └────────┬─────────┘      │
          └────────────────┤ 呼叫同一套函式
          ┌────────────────┴────────────────┐
┌─────────▼─────────┐             ┌─────────▼─────────┐
│ core（純 Python） │             │ blender 層（bpy） │
│ schema、op、曲線、 │──評估結果──▶│ 分析、綁骨、權重、 │
│ 逐影格評估         │             │ bake、驗證、匯出   │
└───────────────────┘             └───────────────────┘
```

- **core 不依賴 `bpy`**：所有動作數學（op 評估、緩動曲線、組合規則）是純函式，可以不開 Blender、直接用標準函式庫 `unittest` 測試（不需安裝任何套件，Blender 內建的 Python 也能跑）。
- **分析、標記點、骨架、預覽權重、`.glb` 匯出也是純 Python**（`critter_rig/geometry`、`critter_rig/io`），所以整條流程不開 Blender 也能跑出可播放的 `.glb`（「預覽路徑」，見 §5.1）。
- **blender 層**只剩與場景互動的薄薄一層：讀模型進場景、把標記點變成可拖拉的物件、用 Blender 的 bone heat 算正式權重、把 core 的評估結果 bake 成關鍵影格、算圖、匯出。

### 5.1 預覽路徑（不需 Blender）

```
模型 .glb/.obj → analyze（標記點＋信心值）→ rig（骨架、依預算）→ 預覽權重（依距離）
→ clips 評估 → 檢查 → 關鍵影格精簡 → .glb（含 extras）→ 讀回比對 → viewer/（three.js）
```

- 指令：`python -m critter_rig preview <模型> [--profile mobile_low|mobile|hero]`，或 `--kind fish|eel|snake|worm|fish_nodorsal` 用內建測試生物。
- **預覽權重只供預覽**：依骨頭距離計算，鰭與身體交界、厚身體的扭轉處會比 Blender bone heat 粗糙；正式產出以 Blender 層的權重為準。報表與 `.glb` extras 都會標示 `preview_skinning`。
- 動作、骨架、標記點的結果與 Blender 路徑共用同一份程式，所以在預覽路徑上調好的 clip，換到 Blender 路徑不需要再改。
- **面板與 CLI 只是兩個入口**：兩者都呼叫 blender 層的同一組函式，結果必須一致。
- Blender MCP 為選用：即時看 viewport 時才用；批次與日常流程一律走無頭 CLI，以節省 token。

## 6. 座標與命名慣例

### 6.1 生物空間（Blender 內）

- 單位：公尺；另以 **BL（body length，身長）** 作為動作參數的長度單位，讓參數與模型大小無關。
- 前方（頭的方向）＝ Blender `-Y`；上方 ＝ `+Z`；左右 ＝ `±X`（`+X` 為生物的左側）。
- 分析階段會把模型旋轉、平移到此空間：頭朝 `-Y`、身體中心在原點、腹部朝 `-Z`。旋轉結果寫進 `creature.json`，原始檔不改。

### 6.2 匯出對應

- glTF：使用 Blender 官方匯出器的 `+Y up` 轉換，生物前方對應 glTF `+Z`。
- Cocos、Unity、three.js 的前方慣例不同，v0.1 **不在匯出時替引擎旋轉**，而是在報表中寫明前方軸向，並在 M3 實際匯入 Cocos 驗證後，於文件記錄需要的節點旋轉（見〈未決事項〉）。

### 6.3 骨架命名

| 骨頭 | 說明 |
|---|---|
| `root` | 位於原點，不變形；只接受 `translate`／`rotate`／`scale`／`roll` 的整體位移 |
| `spine_00` … `spine_NN` | 由頭到尾的脊椎鏈；`spine_00` 為頭 |
| `fin_L_00…`、`fin_R_00…` | 左右胸鰭鏈 |
| `fin_D_00…`、`fin_V_00…` | 背鰭、腹鰭（選用） |
| `tail_fin_00…` | 尾鰭（選用；沒有時尾鰭由最後幾節 `spine` 帶動） |

每節脊椎都有正規化位置 `u ∈ [0, 1]`（0 ＝頭、1 ＝尾），由骨頭在中心線上的弧長比例決定。所有 op 以 `u` 指定作用範圍。

### 6.4 骨頭局部軸向

綁骨時固定每根骨頭的 roll，讓所有 op 的轉軸意義一致：

- 骨頭局部 `+Y`：沿骨頭由頭往尾方向。
- 骨頭局部 `+Z`：對齊生物的上方（生物空間 `+Z`）。
- 因此 `yaw`（左右擺）＝ 繞局部 `Z`、`pitch`（上下擺）＝ 繞局部 `X`、`roll`（繞身體軸）＝ 繞局部 `Y`。
- 鰭骨的局部 `+Y` 沿鰭往外，局部 `+Z` 取最接近生物上方的方向。

### 6.5 影格語意

- 影格編號 0 … `frames`（含兩端），長度 ＝ `frames / fps` 秒。
- 循環動作中，第 `frames` 格必須等於第 0 格。
- `at: [start, end]` 為閉區間（含兩端）。

### 6.6 骨架範本與動作共用（核心賣點）

所有綁好的生物都符合同一個**骨架範本**，相當於 Mixamo 的固定人形骨架：

- 相同的骨頭命名（§6.3）、相同的局部軸向（§6.4）、相同的生物空間（§6.1）。
- 脊椎以 `u`（0 ＝頭、1 ＝尾）定位，不以骨頭編號定位。
- 動作參數以 BL 與角度表示，不使用公尺或骨頭編號。

因此：

- **任何一份 clip JSON 都能直接套用到任何一隻綁好的生物**，不需要重定向。脊椎節數不同（例如一隻 6 節、一隻 10 節）也沒關係，op 依各骨頭的 `u` 自動取值。
- 大魚、小魚、鰻、蛇可以共用同一個動作庫；調整一份 `swim.json`，所有生物的游動一起更新。
- 某隻生物沒有的鰭（例如沒有背鰭），針對該鰭的 track 會自動略過，並在報表中註記；這不算錯誤。

## 7. 流程

### 7.1 `analyze`：分析模型

輸入：`.glb` / `.gltf` / `.fbx` / `.obj` / `.blend`（單一網格或多網格合併）。

1. 上方預設信任匯入檔的上方軸向；身體方向取垂直於上方的平面上，頂點 PCA 的第一主軸。（神仙魚這類身高大於身長、或河豚這類接近圓形的魚，直接 PCA 容易把上下誤判為身體方向。）
2. 沿主軸切 N 片（預設 48），每片取截面中心，平滑後得到中心線；同時記錄每片截面半徑（身體粗細曲線）。
3. 偵測鰭：找出明顯突出於身體粗細曲線、且很薄的頂點群集，依位置分成左右胸鰭、背鰭、腹鰭、尾鰭；左右胸鰭以對稱性互相印證。偵測到的鰭頂點在重算中心線時排除，避免中心線被鰭拉偏。
4. 猜測頭的方向（依粗細曲線、截面面積分布等啟發式）。
5. 依以上結果**放置標記點**（§7.2），每個標記點附信心值。
6. 輸出 `creature.json` 草稿與一張俯視、側視的標註圖（agent 與報表使用）。

### 7.2 標記點（像 Mixamo 的拉關節點，但預先自動放好）

標記點是 Blender 的 Empty 物件，放在 `critter_rig_markers` collection 中：

| 標記點 | 意義 | 必要 |
|---|---|---|
| `mk_head` | 頭尖（吻端） | 必要 |
| `mk_tail` | 脊椎末端（尾鰭根部；沒有尾鰭時為尾尖） | 必要 |
| `mk_up` | 背部上方的一點；從中心線指向它的方向即為「上方」 | 必要 |
| `mk_spine_1` … `mk_spine_3` | 脊椎控制點（預設在 u = 0.25、0.5、0.75）；中心線為通過頭、控制點、尾的平滑曲線 | 必要（自動放置） |
| `mk_fin_L_root` / `mk_fin_L_tip` | 左胸鰭根部、尖端 | 有該鰭才有 |
| `mk_fin_R_root` / `mk_fin_R_tip` | 右胸鰭 | 同上 |
| `mk_fin_D_root` / `mk_fin_D_tip` | 背鰭 | 同上 |
| `mk_fin_V_root` / `mk_fin_V_tip` | 腹鰭 | 同上 |
| `mk_tail_fin_tip` | 尾鰭尖端 | 同上 |

規則：

- 每個標記點有自訂屬性 `confidence`（0–1）與 `confirmed`（布林）。
- 信心值低於 `thresholds.json` 的 `markers.min_confidence`（預設 0.7）的標記點，在 viewport 中以紅色、較大尺寸顯示。
- 使用者拖拉過的標記點自動設為 `confirmed: true`。
- 要新增漏抓的鰭：面板上按「新增鰭」並選擇種類，會在預設位置建立一組 root／tip 標記點，再拖到正確位置。
- 要刪除誤抓的鰭：直接刪除那組標記點。
- 上方若判錯，所有 clip 的 `yaw` 與 `pitch` 會對調；因此 `mk_up` 的信心值計算偏保守，有疑慮時一律標紅。
- 標記點的最終位置（換算到生物空間）寫進 `creature.json`。`creature.json` 也可以直接指定所有標記點，完全覆蓋自動分析。
- agent 流程中，Claude 遇到低信心標記點時，出示標註圖並請使用者在 Blender 裡修正，不自行假設。

### 7.3 `rig`：綁骨

綁骨只讀取標記點，不重新分析模型。

1. 以 `mk_head` → `mk_spine_*` → `mk_tail` 建立中心線，依骨頭預算（`thresholds.json` 的 `bones.spine_max`）沿中心線放置脊椎鏈；骨頭長度依弧長平均分配，可選擇在尾端加密。
2. 以 `mk_up` 決定每根骨頭的 roll（§6.4）。
3. 對每組鰭標記點，由 root 到 tip 放鰭骨（預設 1 節，最多 `bones.fin_max_per_chain` 節），父骨為最近的脊椎骨；有 `mk_tail_fin_tip` 時建立 `tail_fin` 鏈，父骨為最後一節脊椎。
3. 建立 `root`，所有骨頭的頂層父骨為 `root`。
4. 預算分配：總數（`root` ＋ 脊椎 ＋ 鰭）不得超過 `bones.max`。超出時依序：
   1. 每條鰭鏈減到 1 節；
   2. 合併小鰭（`fin_D`、`fin_V` 改由最近的脊椎骨帶動，不另設骨頭）；
   3. 減少脊椎節數，但不少於 `bones.spine_min`。

   仍超出時停止並回報。

### 7.4 `skin`：權重（包含在 `rig` 子指令中）

1. 先用 Blender 自動權重（bone heat）。
2. 失敗判定：出現 `Bone Heat Weighting: failed`，或有任何頂點權重總和為 0。
3. 失敗時的備案：
   - 複製網格並做 voxel remesh（體素大小依 BL 計算），得到乾淨的替身；
   - 在替身上計算自動權重；
   - 以 Data Transfer（最近面、插值）把權重轉回原網格。
4. 鰭的頂點由自動權重自然分給鰭骨；若使用者另外建立了 `fin_L`、`fin_R`、`fin_D`、`fin_V`、`tail_fin` 頂點群組，則以群組為準，權重優先指給對應鰭骨，並與脊椎骨在交界處平滑過渡（進階選項，不是必要步驟）。
5. 後處理：正規化、每頂點最多 4 根骨頭（`thresholds.json` 的 `skin.max_influences`）、清除小於 0.01 的權重後再正規化。
6. 預覽權重（不經 Blender，`geometry/skin.py`）：依距離算出後，在權重突變處（相鄰頂點差 > 0.25，多半是鰭根、尾鰭）沿網格擴散平滑，範圍約 `skin.smooth_radius_bl`（預設 0.04 BL）；同位置的接縫頂點先合併，拿到相同權重。2 根骨的設定在三根骨交會處（鰭＋兩節脊椎）必須丟一根，仍會有小階梯，所以 `weight_gradient` 上限放寬。

### 7.5 `clips`：產生動作

1. 讀入 `clips/*.json`（預設動作組在 `presets/clips/`）。
2. 先以 JSON Schema 驗證；不合格就停止，並回報欄位與原因。
3. core 逐影格評估每個 track，依 §8.4 的組合規則得到每根骨頭每一格的姿勢。
4. blender 層把結果 bake 成 Action（一個 clip 一個 Action），推進 NLA，並以 `clip.name` 命名。
5. 依容許誤差精簡關鍵影格（`thresholds.json` 的 `keys.reduce_tolerance_deg`）。

### 7.6 `validate`、`export`

見 §10、§11。

### 7.7 `run`

依序執行 analyze → rig → clips → validate → export。

- 所有標記點的信心值都達到門檻，或已經 `confirmed` → 不需要人介入，直接跑完。
- 有任何標記點低於門檻且未確認 → 停在 analyze 之後，把該生物與低信心標記點列進報表，等人在 Blender 裡修正後重跑；批次中的其他生物照常處理。

## 8. 動作規格（motion spec）

### 8.1 Clip 結構

```json
{
  "$schema": "../schema/motion.schema.json",
  "name": "hit_recoil",
  "fps": 30,
  "frames": 24,
  "loop": false,
  "root_policy": "in_place",
  "seed": 1,
  "tracks": [
    { "op": "translate", "target": "root", "dir": "back", "amount": 0.3,
      "curve": "back_out", "at": [0, 8], "return": true, "return_at": [8, 20] },
    { "op": "wave", "axis": "yaw", "amp": 18, "cycles": 2, "wavelength": 0.8,
      "span": [0.3, 1.0], "amp_profile": { "type": "power", "p": 1.5 },
      "envelope": { "in": 2, "out": 6 }, "at": [6, 24] }
  ]
}
```

| 欄位 | 說明 |
|---|---|
| `name` | Action 名稱；英數與底線 |
| `fps` | 預設 30 |
| `frames` | 長度（影格數） |
| `loop` | 是否為循環動作；`true` 時套用 §8.5 的迴圈保證 |
| `root_policy` | `in_place`（預設）：`root` 在最後一格必須回到原點；`free`：允許位移，報表會標示 |
| `seed` | 隨機類 op（如 `shake`）使用的種子；保證可重現 |
| `tracks` | op 清單；依 §8.4 組合 |

### 8.2 共通參數

| 參數 | 說明 |
|---|---|
| `target` | `root`、`spine`（預設）、`fin_L`、`fin_R`、`fin_D`、`fin_V`、`tail_fin`、`fins`（所有鰭） |
| `span` | `[u0, u1]`，只作用於這段鏈；預設 `[0, 1]` |
| `falloff` | span 邊界的淡入淡出寬度（以 `u` 計），預設 0.1 |
| `amp_profile` | 振幅沿鏈分布：`{"type":"flat"}`、`{"type":"power","p":…}`（尾端較大）、`{"type":"points","values":[[u,w],…]}` |
| `at` | `[start, end]` 影格區間，預設整段 |
| `envelope` | `{"in": n, "out": n}` 以影格數淡入淡出強度 |
| `curve` | 緩動曲線：`linear`、`ease_in`、`ease_out`、`ease_in_out`、`back_out`、`elastic_out`、`bounce_out` |
| `axis` | 骨頭局部的轉軸：`yaw`（左右擺）、`pitch`（上下擺）、`roll`（繞身體軸） |

單位：角度用「度」、距離用 BL、時間用影格。

### 8.3 v0.1 的 op

| op | 作用 | 主要參數 |
|---|---|---|
| `wave` | 沿鏈傳遞的正弦波（行進波），游動的核心 | `axis`、`amp`、`cycles`（在 `at` 區間內擺幾次）或 `freq_hz`（只限非循環）、`wavelength`（BL）、`phase`、`decay`（振幅隨時間衰減，只限非循環） |
| `translate` | 整體位移（只作用於 `root`） | `dir`（`forward`/`back`/`up`/`down`/`left`/`right`）、`amount`（BL）、`curve`、`return`、`return_at` |
| `rotate` | 旋轉一根或一段骨頭 | `axis`、`angle`、`curve`、`return`、`return_at` |
| `scale` | 縮放（出場彈出、受擊壓扁） | `factor`（可為 `[x,y,z]`）、`curve`、`return`、`return_at` |
| `shake` | 帶種子的抖動 | `amp`、`freq_hz`、`decay`、`axes` |
| `curl` | 把一段鏈捲起來，總角度沿 span 分配 | `axis`、`angle`（總角度）、`curve`、`return` |
| `roll` | 繞身體軸翻轉（翻肚） | `angle`、`curve`、`return` |
| `fin_flutter` | 鰭的擺動 | `target`、`amp`、`cycles`/`freq_hz`、`lr_phase`（左右相位差，度） |

`wave` 的定義（每節脊椎 i、影格 t）：

```
θ_i(t) = amp · w(u_i) · E(t) · sin( 2π · c · (t − t0) / (t1 − t0) − 2π · u_i / λ + φ )
```

- `w(u)`：`amp_profile` 乘上 `span`／`falloff` 的權重
- `E(t)`：`envelope` 與 `decay`
- `[t0, t1]`：`at` 區間（預設 `[0, frames]`）；`c`：`cycles`，即區間內擺動的次數
- `λ`：`wavelength`（換算為 u）；`φ`：`phase`
- 使用 `freq_hz` 時，以 `freq_hz · (t − t0) / fps` 取代 `c · (t − t0) / (t1 − t0)`
- 例：`at: [6, 24]`、`cycles: 2` → 影格 6 到 24 之間擺兩次

### 8.4 組合規則

1. 每個 track 對每根受影響的骨頭產生一個「局部增量」：旋轉（Euler，度）、位移、縮放。
2. 同一根骨頭上的多個 track：
   - 旋轉增量以 Euler 角（度）**逐軸相加**（yaw = 局部 Z、pitch = 局部 X、roll = 局部 Y），所以 track 的順序不影響結果；
   - 位移增量相加；
   - 縮放增量相乘。
3. 增量疊加在綁骨時的靜止姿勢上：骨頭旋轉模式固定為 Blender 的 `XYZ` Euler，也就是 `R = Rz · Ry · Rx`（四元數 `q = qz * qy * qx`，先轉 X）；局部姿勢 `q_local = q_rest * q_delta`。root 的位移以身長（BL）為單位：`loc = delta.loc × BL`。
4. 評估結果只取決於 clip JSON、`creature.json` 與 `seed`；同樣的輸入必得到完全相同的輸出（測試中以雜湊比對）。

### 8.5 迴圈保證

- `loop: true` 時，`wave`、`fin_flutter` 一律使用整數 `cycles`，`at` 必須是整段 `[0, frames]`；Schema 禁止在循環動作中使用 `freq_hz`。
- 循環動作中的 `wave`、`fin_flutter` 禁止使用 `decay` 與 `envelope`：兩者會讓振幅在接縫處歸零，每次循環都會出現明顯的「一頓」。
- `shake` 在循環動作中須搭配 `envelope` 讓頭尾強度歸零，或改用週期性雜訊（以 `cycles` 指定）。
- `translate`、`rotate`、`scale`、`curl`、`roll` 在循環動作中必須 `return: true`。
- 驗證時比較第 0 格與第 `frames` 格的姿勢（見 §10）。

### 8.6 op 外掛介面

每個 op 是 `core/ops/` 底下的一個檔案：

```python
@register_op("wave")
class Wave(Op):
    schema = {...}            # 此 op 參數的 JSON Schema 片段，併入 motion.schema.json

    def evaluate(self, ctx: OpContext, frame: int) -> dict[str, Delta]:
        """回傳 {骨頭名稱: 局部增量}；純函式，不得使用 bpy、不得有隱藏狀態。"""
```

`OpContext` 提供：骨頭清單與各自的 `u`、鰭鏈、`fps`、`frames`、`loop`、`seed`、BL。

新增 op 時必須同時附上：Schema 片段、單元測試（至少含迴圈與可重現性測試）、`docs/ops.md` 的說明與範例。

## 9. 預設動作組

放在 `presets/clips/`，每個都是普通的 clip JSON，可以直接修改。

| clip | 類型 | 內容 |
|---|---|---|
| `swim` | 循環 | `wave`（yaw，尾端加重）＋ `fin_flutter` |
| `idle` | 循環 | 小幅、慢速的 `wave` ＋ 輕微上下浮動（`translate` up/down 往返） |
| `turn_left` / `turn_right` | 非循環 | `curl`（yaw）帶向一側再回正，疊加 `wave` |
| `dash` | 非循環 | 短暫高頻、大幅度的 `wave`，再衰減回游動 |
| `hit` | 非循環 | `shake` ＋ 往後的 `translate` 與 `return` |
| `death` | 非循環 | `curl`、`roll` 180°（翻肚）、`wave` 衰減至 0；`root_policy: free`（允許上浮） |
| `spawn` | 非循環 | `scale` 由 0.001 彈出（`back_out`）＋ `wave` 淡入；不從 0 開始，避免部分引擎出現退化矩陣 |

## 10. 驗證與報表

### 10.1 檢查項目

| 檢查 | 條件 | 預設門檻（`thresholds.json`） |
|---|---|---|
| `schema` | clip、creature JSON 通過 Schema | — |
| `loop_seam` | 循環動作第 0 格與最後一格的差異 | 旋轉 ≤ 0.5°、位移 ≤ 0.001 BL |
| `root_policy` | `in_place` 的 clip 最後一格 `root` 回到原點 | ≤ 0.001 BL |
| `joint_limit` | 任一脊椎骨相對父骨的旋轉 | ≤ 45°（可依生物調整） |
| `bone_count` | 骨頭總數 | ≤ `bones.max`（預設 16） |
| `max_influences` | 每頂點骨頭數 | ≤ 4 |
| `unweighted_verts` | 權重總和為 0 的頂點 | 0 |
| `weight_gradient` | 相鄰頂點（同位置的接縫頂點視為同一點）任一骨頭權重差 ÷ 邊長，取最大值，單位每 BL。太大＝鰭根皺摺、收鰭時鋸齒 | ≤ 45；`mobile_low`（2 根骨）≤ 80 |
| `key_reduction` | 精簡後與 bake 結果的最大誤差；關鍵影格數以**匯出後的 `.glb`** 計算 | ≤ 0.25° |
| `export_roundtrip` | 匯出後重新匯入，抽樣比對姿勢 | 旋轉 ≤ 0.5° |
| `determinism` | 同一輸入跑兩次，core 評估結果的雜湊相同；匯出檔的姿勢在容許誤差內相同 | 只在測試中執行 |

所有門檻都是**初始值，需要實測校正**，不是既定事實。

### 10.2 報表

- `report.json`：每隻生物、每個 clip 的檢查結果、骨頭數、關鍵影格數、前方軸向。
- `report.html`：同上內容，並為每個 clip 附**縮圖條**（俯視與側視各 8 格，使用 Workbench 算圖）。Workbench 在無頭模式下仍需要 OpenGL 環境，沒有顯示環境的 CI 可能跑不起來，因此縮圖在 CI 中為選用。
- 選用：每個 clip 輸出一個 GIF。
- 報表只用檔名識別模型，不寫入完整路徑、使用者名稱等個人資訊。

## 11. 匯出

- 主要格式：`.glb`（一個生物一個檔，內含所有 clip 作為獨立動畫）。
- 次要格式：`.fbx`。
- 只匯出變形骨與 `root`；關閉不需要的選項（例如相機、燈光）。
- 確認 glTF 匯出器的動畫取樣設定（Sampling Animations 等）：若匯出時會逐格重新取樣，§7.5 的關鍵影格精簡就會失效。匯出參數固定寫在程式中，並在 M3 驗證。
- 匯出後做 roundtrip 檢查（§10）。
- 提供一個 three.js 的簡易預覽頁（`viewer/`），可切換 clip 檢查播放效果。
- Cocos 匯入在 M3 手動驗證一次，並將結果寫進 `docs/engines.md`。

## 12. 手機預算（`thresholds.json` 預設值）

效能設定分成三個 profile，用 `--profile` 選，預設 `mobile`：

| profile | 骨頭上限 | 脊椎節數（上限／下限） | 每個頂點受幾根骨頭影響 | 關鍵影格精簡容差 | 適用 |
|---|---|---|---|---|---|
| `mobile_low` | 10 | 6／4 | 2 | 0.6° | 同畫面大量（魚群、小怪） |
| `mobile` | 16 | 10／5 | 4 | 0.25° | 一般角色 |
| `hero` | 32 | 20／8 | 4 | 0.1° | 主角、特寫、Boss |

- 個別覆寫：`--max-bones N`、`--max-influences 1..4`、`--fin-bones N`（每條鰭幾根骨頭）。
- 預算不夠時依序刪減：每條鰭先縮成 1 根 → 背鰭、腹鰭併入脊椎（不另外長骨頭）→ 脊椎減節，直到 `spine_min`；仍放不下就失敗並說明原因。每一步都寫進報表 `notes`。
- 動作 JSON 不受影響：op 依 `u`（0 頭 → 1 尾）作用，同一份 clip 套在 6 節或 20 節脊椎上都成立。
- 其餘門檻不分 profile：`fps 30`、`max_clip_frames 120`、迴圈接縫 0.5°／0.001 BL、脊椎關節上限 45°、標記點信心門檻 0.7、匯出讀回誤差 = 精簡容差 ＋ 0.05°。

以上數字是起點，需依目標機型與實際的魚群數量校正。骨頭數只是效能的一部分，同樣重要的還有：頂點數、每頂點骨頭數、同畫面隻數、引擎是否用 GPU skinning／instancing、動畫是否在畫面外暫停更新。

## 13. Blender 面板（v0.1 最小版）

以 Blender 擴充套件安裝，位於 3D 視窗側欄（N 面板）的「Critter Rig」分頁。面板只是入口，所有按鈕都呼叫與 CLI 相同的函式。

| 區塊 | 功能 |
|---|---|
| 1. 分析 | 按「分析」→ 自動放置標記點；列出低信心標記點，點選即可在 viewport 中選取並聚焦；「新增鰭」下拉選單（左胸鰭、右胸鰭、背鰭、腹鰭、尾鰭）；「全部確認」按鈕 |
| 2. 綁骨 | 按「綁骨」→ 建立骨架與權重；顯示骨頭數與預算；權重若改用 voxel 替身，在此註明 |
| 3. 動作 | 動作清單（預設動作組 ＋ 專案內的 `clips/*.json`），可勾選要套用哪些；按「套用」產生動作；點選清單中的動作即在時間軸播放預覽；「重新載入 JSON」按鈕（Claude 改完 JSON 後按一下即可看到結果） |
| 4. 匯出 | 選格式（`.glb`／`.fbx`）與輸出路徑；按「匯出」→ 執行驗證與匯出，顯示通過或失敗的項目數，並可打開 `report.html` |

v0.1 的面板不做：動作參數的滑桿編輯、曲線編輯器、自訂 gizmo。要調整動作參數就改 JSON（手動或請 Claude 改），再按「重新載入 JSON」。

## 14. Agent 層（給 Claude 的 skill）

`skill/critter-rig/SKILL.md` 規定：

1. **只寫 JSON**：Claude 只能新增或修改 `clips/*.json` 與 `creature.json`；禁止用 `bpy` 直接寫關鍵影格。
2. **先驗證再生成**：先跑 `python -m critter_rig validate`（Schema 與規則），通過後才 `preview`／bake。
3. **省 token**：預設只讀 `report.json` 的摘要；需要判斷外觀時才看縮圖條，不看逐格截圖。
4. **翻譯原則**：口語描述 → 對應的 op 與參數，例如「慢一點」→ `python -m critter_rig retime <clip> 1.5`（拉長所有影格區間，保留 `cycles` 與幅度）；「大力一點」→ 提高 `amp`／`angle`。
5. **需要問人的情況**：有低信心且未確認的標記點（出示標註圖，請使用者在 Blender 裡拖拉修正）、驗證失敗且調參數無法解決、需求超出現有 op。
6. **需要新 op 時**：先向使用者說明現有 op 做不到的原因，並提出新 op 的設計（含參數）；使用者同意後才依 §8.6 實作，含測試與文件。
7. **Blender MCP 為選用**：只有使用者想即時看 viewport 時才用；其餘一律走 CLI。

## 15. Repo 結構

```
critter-rig/
  critter_rig/               Python 套件，只用標準函式庫
    core/                    schema、op、曲線、評估、關鍵影格精簡（不 import bpy）
      ops/                   一個 op 一個檔案
    geometry/                網格、測試生物產生器、analyze、rig、預覽權重
    io/                      .glb 讀寫、.obj 讀取
    pose.py  checks.py  pipeline.py  cli.py
    blender/                 （M1 起）bpy 薄層：場景、bone heat 權重、bake、匯出
  schema/motion.schema.json  由 op 定義產生（`python -m critter_rig schema`）
  presets/clips/             預設動作組
  examples/clips/            prompt 範例產出的 clip
  thresholds.json            含 profile
  skill/critter-rig/SKILL.md
  viewer/                    three.js 預覽頁
  tests/                     unittest，不需 Blender
  docs/blender-smoke-test.md 在裝了 Blender 的電腦上的驗收清單
```

指令：`python -m critter_rig {preview, analyze, validate, retime, schema, make, profiles}`；在 Blender 內為 `blender -b --python-expr "import critter_rig.cli as c; c.main([...])"`。

## 16. 測試素材與授權原則

- 測試與範例只使用**程式產生的網格**或 **CC0** 素材。
- **不放**任何公司模型、遊戲素材、內部規格。
- **不放** Tripo 等生成服務的產出（授權條件不明）。
- `core/` 的單元測試必須能在沒有 Blender 的 CI 上執行。

## 17. 里程碑

| 里程碑 | 內容 | 完成條件 |
|---|---|---|
| **M0** | core：schema、8 個 op、組合規則、曲線；測試網格產生器（可產生帶不同鰭組合的魚、鰻、蛇）。另外先做了不需 Blender 的預覽路徑（analyze、rig、預覽權重、.glb、viewer），M1–M3 的 Blender 部分改成在它之上加薄層 | `python -m unittest discover -s tests -t .` 全過；迴圈與可重現性測試涵蓋每個 op；同一份 clip 在不同脊椎節數的骨架上評估結果一致（依 `u`） |
| **M1** | analyze、標記點自動放置與信心值、rig、skin（含 voxel 替身備案） | 程式產生的魚、鰻、蛇：標記點與已知的正確位置誤差在門檻內；都能綁好，`unweighted_verts = 0`、`max_influences ≤ 4` |
| **M2** | clips bake、預設動作組、validate、報表與縮圖條、**Blender 面板** | 三種測試生物的 8 個預設 clip 全部通過檢查；在面板上完成「分析 → 修正一個標記點 → 綁骨 → 套用 → 預覽」 |
| **M3** | glTF／FBX 匯出、roundtrip、three.js 預覽、Cocos 手動驗證、agent skill | 一條 `run` 指令從模型產出可播放的 `.glb`；Claude 依 prompt 新增一個 clip 並通過驗證 |

v0.1 之後的候選：面板內的參數滑桿與曲線編輯、多腳生物（IK 步態）、選用的 AnyTop 等生成模型後端。

## 18. v0.1 驗收標準

1. 給一個測試魚網格，標記點全部高於信心門檻時，執行 `run` 不需人介入即可產出含 8 個 clip 的 `.glb`，且 §10 的所有檢查通過。
2. 標記點有低信心時，`run` 停下並在報表中列出；在 Blender 面板修正後重跑即可完成。
3. 同一份預設動作組套用到魚、鰻、蛇三種測試生物，全部通過檢查，不需要針對個別生物修改 JSON。
4. 同一輸入跑兩次，core 評估結果的雜湊相同，匯出檔的姿勢在容許誤差內相同。
5. 匯出的 `.glb` 可在 three.js 預覽頁正確播放，循環動作沒有可見的接縫。
6. 透過 skill，Claude 能依一句口語描述新增一個 clip，且過程中沒有直接寫入任何關鍵影格。

## 19. 未決事項

1. **名稱**：已定為 `critter-rig`（GitHub 上查無同名專案）。Python 套件名稱不能有連字號，程式內的套件名稱用 `critter_rig`。
2. **授權**：已定為 GPL-3.0（2026-12-07），整個 repo 同一授權，與 Blender 外掛相容。工具產出的動畫與模型不受此授權約束。
3. **Blender 最低版本**：建議 4.2 LTS 以上（擴充套件格式），待確認。
4. **引擎前方軸向**：Cocos、Unity、three.js 的前方慣例與匯出軸向的對應，M3 實測後定案。
5. **標記點信心門檻**：0.7 是暫定值；M1 以測試生物量出各標記點的實際誤判率後校正，必要時每種標記點用不同門檻（例如 `mk_up` 更嚴格）。
6. **鰭偵測的準確率**：v0.1 已做自動偵測加人工修正；扁平魚（比目魚、魟魚）、鰭與身體黏在一起的造型可能常常誤判，M1 實測後決定是否需要針對這類生物的特別處理。
7. **骨頭預算預設值**：16 根是否適合捕魚機的同屏數量，需要實機量測後校正。
8. **面板入口的 Blender 版本相容性**：擴充套件格式需要 Blender 4.2 以上，與第 3 項一併決定。
