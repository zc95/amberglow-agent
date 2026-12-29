# 摄影后期处理 · Lightroom Classic、Lightroom 与 Photoshop

## 原片管理

### 导入后怎样保留原片

在 Lightroom Classic 导入存储卡时确认复制目的地、命名方式和可用空间。从硬盘已有目录添加照片时，先确认原文件位置是否长期可用。清卡前检查主存储和独立副本，随机打开几张 RAW，确认能读取原始数据。

一组 RAW+JPEG 导入后，可以按拍摄时间检查第一张、最后一张和一段连拍。若只看到一个缩略图，查实际文件夹里是否同时存在两种扩展名。离开存储卡后再次读取原始文件，确认引用没有仍指向卡内路径。

[Adobe｜导入选项](https://helpx.adobe.com/in/lightroom-classic/desktop/import-photos/photo-video-import-options.html)

### 备份 Lightroom 目录等于备份照片吗

目录保存照片位置、整理和编辑信息。备份目录并不会自动把所有原片复制进去。建议分别备份目录和照片文件，定期在另一位置测试能否打开目录、找到原片并导出完整尺寸。

例如更换电脑时，复制目录文件只能带走管理信息。还需要复制照片目录，并在新环境重新关联路径。检查一张老照片能否进入修改界面、放大查看细节并导出全尺寸，可以发现只有预览而没有原片的情况。

[Adobe｜Lightroom Classic 目录备份](https://helpx.adobe.com/lightroom-classic/desktop/manage-catalogs-and-files/back-catalog.html)

## 曝光与色彩

### 8 位和 16 位修图差别

每通道 8 位能表达 256 个编码级别，16 位能容纳更多中间层次。大幅调整平滑天空时，较高位深能降低多次运算带来的色阶断裂。把已经断层的 JPEG 转为 16 位，只增加后续运算空间，失去的原始层次不会自动出现。

RAW 记录的位深、编辑文档的位深和最终显示设备能表现的层次是不同环节。需要大幅拉曲线时，可先保留高位深工作文件，输出分享版时再转换。检查蓝天渐变时同时看原图和导出的文件，区分编辑损失和压缩损失。

[Cambridge in Colour｜位深](https://www.cambridgeincolour.com/tutorials/bit-depth.htm) · [Adobe｜位深](https://helpx.adobe.com/photoshop/desktop/adjust-color/color-modes/bit-depth-in-photoshop.html)

### 晚霞先压高光还是先提阴影

在 Lightroom Classic 中先用曝光确定主体的整体亮度，再用高光观察亮云纹理，阴影控制建筑暗部细节。最后检查白色和黑色端点。暗部提得过高会显露噪点，原片已完全溢出的通道也难靠滑块补回。

例如逆光城市照片里楼体偏暗、天空层次尚好。若全局加曝光使云变白，先退回原值，改用阴影和局部蒙版提亮建筑。关掉调整检查黑色区域还在不在，避免把夜幕里的暗部全部提成一层灰。

[Adobe｜影调与颜色](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/image-tone-color.html)

### 白平衡吸管该点哪里

选择本应中性的灰色表面，避免有颜色的墙、强反光和过曝白点。把自动校正作为参考，再看暖色光是否被抵消太多。RAW 的色温和色调有更大的调整空间，同场景多张可选一张作基准。

先挑一张同时有人脸和灰色物体的照片做校正。若灰色看起来准确但肤色仍偏绿，检查人脸是否受草地或墙面反光。同步到同组前，确认照明没有从日光切换成路灯。两种光线下的照片应该分开调整。

[Adobe｜白平衡选择器](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/image-tone-color.html) · [Adobe｜Camera Raw](https://helpx.adobe.com/camera-raw/desktop/get-started/overview-and-setup/introduction-camera-raw.html)

### 只让橙色云彩更亮

在颜色混合器中区分色相、饱和度和明亮度。先小幅提高橙色的明亮度，再看黄色和红色过渡。若肤色或路灯也随之改变，就缩小调整范围。提高整张饱和度容易把原本自然的颜色一起推得过浓。

用目标调整工具在云层代表区域拖动时，观察实际变化的是哪几个颜色范围。看似橙色的晚霞往往跨红、橙和黄。把相邻颜色拉向完全相反的方向容易让渐变断开，应先用小幅调整比较天空过渡。

[Adobe｜颜色混合器](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/color-mixer.html) · [Adobe｜局部蒙版](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/masking.html)

## 天空与局部调整

### 天空亮、地面暗怎么分开调

在 Lightroom Classic 用选择天空创建蒙版，打开叠加显示，检查山脊、树枝和楼顶边缘。误选区域用减去画笔清理，漏选处再添加。单独调低天空亮度，地面另建蒙版调整。最后关闭叠加看边缘有没有光晕。

建筑边缘复杂时，把蒙版叠加颜色换成与天空反差大的颜色，并将视图放大。降低调整强度后若轮廓变自然，可能是天空压得过暗。要同时表现山顶雾气，可保留部分渐变过渡，不必把边界处理得像剪纸。

[Adobe｜选择天空与添加、减去蒙版](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/masking.html)

### 线性渐变还是亮度范围

天空从顶部到地平线逐渐变亮时，先用线性渐变控制过渡。山体突入天空时，结合亮度范围限制到亮部，或减去山体。拉开渐变过渡区能缓解明显分界，亮度范围过窄则可能让同一片云出现生硬断层。

例如只想压暗天空上沿，先从画面上方向山脊拉一条长渐变，再与亮度范围取交集。若下方水面的亮反光也被选中，检查渐变终点和蒙版组合方式，优先用空间范围排除它。

[Adobe｜渐变与范围蒙版](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/masking.html)

### 轮廓有白边如何排查

关闭局部蒙版、锐化和强烈的明暗调整，逐项打开找出白边来源。若只在天空和建筑交界出现，检查蒙版是否漏选边缘。若许多细线都有亮边，降低锐化半径与强度，按实际展示尺寸复查。

把原图与调整后版本切换查看。如果原片里已经有边缘色带，先检查色差和过曝。若只有套用预设后出现，先减小局部反差，再逐步恢复。对大幅打印，既要近看轮廓，也要缩小看山体与天空的整体亮度关系。

[Adobe｜蒙版](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/masking.html) · [Adobe｜锐化参数](https://helpx.adobe.com/lightroom/web/edit-photos/apply-effects/adjust-details.html)

## 镜头与几何

### 建筑歪斜和广角桶形畸变

先应用与镜头匹配的配置文件，减轻桶形或枕形弯曲。再用引导式 Upright 沿真实竖直的建筑边缘画参考线。校正后检查人物比例和空白边缘，最后裁切。没有真实垂直参照时，避免强拉山坡或倾斜的物体。

若校正后楼顶显得不自然地宽，减小垂直校正强度或调整纵横比例。广角建筑可以保留少量自然汇聚。检查四角有没有出现无内容边缘，最终裁切前留意门窗和人物是否被切断。

[Adobe｜镜头校正](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/retouch-photos.html) · [Adobe｜引导式 Upright](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/guided-upright-perspective-correction.html)

### 树枝边缘有紫边和绿边

先在镜头校正中尝试移除色差。高反差边缘仍有紫色或绿色光边时，放大画面，用去边工具选择问题颜色并控制范围。调整后检查紫花和树叶有没有被误去色。

选择颜色时尽量点在真实的紫色边缘上，避免选到高亮白色背景。若问题只出现在局部树梢，可缩窄色相范围并观察其他区域。放大比较移除前后，同样颜色的衣物不要出现灰边。

[Adobe｜移除色差与去边](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/retouch-photos.html)

## 降噪与锐化

### 夜景彩色斑点和亮度颗粒

在接近 100% 的放大比例分别检查天空和建筑。颜色降噪针对彩色杂点，明度降噪针对亮暗颗粒。先控制干扰最大的噪点，再回到主体看细纹是否还在。过度降噪容易把云层和皮肤抹平。

先完成主要曝光和阴影调整，再判断噪点严重程度。放大查看一块暗天空和一处带细纹的墙面，若天空已干净但墙面变成光滑色块，应降低降噪强度。发布小图时别只依据极大放大倍率做决定。

[Adobe｜Lightroom 网页版细节调整](https://helpx.adobe.com/lightroom/web/edit-photos/apply-effects/adjust-details.html)

### 只锐化山脊，别把天空颗粒一起放大

在 Lightroom 细节调整中，数量控制锐化强弱，半径控制影响边缘的宽度，蒙版限制锐化位置。先让山脊有清楚的边，再提高蒙版限制平滑区域。导出后再看一次实际尺寸，防止输出锐化叠加过强。

先调数量至边缘略有清晰感，再看细小树枝是否产生亮边，最后限制平滑区域的锐化。若原图有手抖造成的双线，继续提高数量只会强调两条边。先换同一组里更清晰的底片。

[Adobe｜锐化与蒙版](https://helpx.adobe.com/lightroom/web/edit-photos/apply-effects/adjust-details.html)

## 多张照片合成

### HDR 合并时树叶有重影

将同一构图的不同曝光照片送入 Lightroom Classic 的照片合并 HDR。手持轻微位移可试自动对齐；云、浪或树叶在帧间移动时，检查去重影叠加范围。运动太大时，选一张主体最自然的单帧或局部混合更可控。

自动对齐主要解决相机位置的小幅变化，去重影针对画面里的物体移动。先只用对齐合并一版，看哪些位置出错，再逐步提高去重影强度。放大检查树冠附近有没有一圈噪点或不连续的天空。

[Adobe｜HDR 合并](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/hdr-photo-merge.html)

### 全景合并与 HDR 全景

单组接片先检查相邻照片是否有重复细节。HDR 全景还需每个机位都有相同数量、相同曝光间隔的包围序列。合并预览时检查建筑是否扭曲、地平线是否弯折、边缘是否被过度裁掉。

例如四个方向、每个方向拍三张包围，先按拍摄时间排出十二张，核对每组三张的曝光偏移一致。若有一组缺照片，先单独检查缺口。接片失败时先用每组的中间曝光试拼，分辨问题来自重叠还是包围序列。

[Adobe｜全景与 HDR 全景](https://helpx.adobe.com/lightroom-classic/desktop/process-and-develop-photos/panorama.html)

### Photoshop 焦点堆栈

把同一构图、不同焦点的照片载入同一文档的不同图层，选中图层后先自动对齐，再用自动混合图层中的堆叠图像。检查花瓣和枝叶交叠处的蒙版。若所有原片在同一条带上都虚，混合无法补出清晰纹理。

合成后可逐个开关图层查看每部分使用了哪一帧。遇到细毛、透明花瓣或风吹枝叶时，保留清晰的一帧并局部修整蒙版。自动对齐会移动图层，最后还要检查四周的透明边。

[Adobe｜合成扩展景深](https://helpx.adobe.com/photoshop/desktop/create-masks/blend-images/create-a-composite-with-extended-depth-of-field.html) · [Adobe｜自动对齐](https://helpx.adobe.com/photoshop/desktop/create-manage-layers/create-layer-compositions/align-image-layers.html)

## 导出交付

### 发网页和送印要不要用一套设置

普通网页分享可从 JPEG、sRGB 和目标平台所需长边像素开始，导出后检查细节和色偏。打印先向输出方确认成品尺寸、色彩配置和锐化要求。需要再次修图时保留原片和编辑记录。

可分别保存网页和印刷两个导出预设。网页版本重点看长边、文件大小、输出锐化和是否保留定位信息。印刷版本先按纸张比例裁切，再核对像素总量。导出后重新打开交付文件确认颜色和尺寸。

[Adobe｜导出文件](https://helpx.adobe.com/lightroom-classic/desktop/export-photos/export-files-disk-or-cd.html) · [Adobe｜图像尺寸](https://helpx.adobe.com/photoshop/desktop/crop-resize-transform/resize-adjust-resolution/resizing-parameters-in-photoshop.html)

### 裁图后照片看起来糊了

先看裁切后还剩多少像素，再看导出时是否二次缩小，以及平台是否又压缩。只调整 PPI 不会增加屏幕显示细节。按计划发布的像素尺寸导出一张，对比本地文件和上传结果，逐步定位清晰度损失。

例如原图已经裁至长边 1800 像素，再输出 3840 像素会触发放大。先导出一张不缩放的原尺寸图，再导出平台目标尺寸，比较边缘和文字。若只有上传后发糊，检查平台缩略图和原图查看模式。

[Adobe｜尺寸和分辨率](https://helpx.adobe.com/photoshop/desktop/crop-resize-transform/resize-adjust-resolution/resizing-parameters-in-photoshop.html) · [Adobe｜导出选项](https://helpx.adobe.com/lightroom-classic/desktop/export-photos/export-files-disk-or-cd.html)
