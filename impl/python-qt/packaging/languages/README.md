# 安装向导语言文件

`ChineseSimplified.isl` 取自 Inno Setup 官方仓库的翻译目录
（<https://jrsoftware.org/files/istrans/> → `Files/Languages/ChineseSimplified.isl`，
适用于 Inno Setup 6.5+），随仓库一起保存。

为什么要放进版本库而不是构建时下载：

- 官方 Inno Setup 安装包**只带英文等少数语言**，简体中文不在里面（本机装在
  `%LOCALAPPDATA%\Programs\Inno Setup 6\Languages\` 里就没有）；
- 构建机常常没有外网或访问 GitHub 受限，临时下载会让「一条命令出安装包」变成
  「先解决网络问题」；
- 语言文件是纯文本、体积 21KB，钉住一份比动态取稳定。

升级时把新版文件覆盖到本目录即可，`uTopilot.iss` 里只引用
`languages\ChineseSimplified.isl` 这个相对路径。
