# coding: utf-8
"""
从 content.xlsx 读取文案需求并逐行组装 content 字符串。

参考实现: E:\\咪咕\\2026年\\专项\\Apple Music\\Agent MCP\\copywriting_demo_clean.py 的 get_contents()

表格列(表头必须包含, 顺序不限):
    姓名, 文案数量, 服务产品, 主题, 受众客群, 下发日期, 邮箱, prefix, suffix

组装规则(与参考实现完全一致):
    写{文案数量}条彩信文案，{服务产品}，主题{主题}，受众{受众客群}，
    {下发日期}日下发，邮箱{邮箱}，prefix: {prefix}，suffix: {suffix}

依赖版本见 requirements.txt；打包程序无需安装。
"""
from pathlib import Path


def get_contents(xlsx_path=None):
    """读取 content.xlsx, 逐行组装 content 字符串。

    返回 (contents 列表, rows 详情列表)。
    每行 content 为一条可投递的文案需求。
    """
    import openpyxl

    if xlsx_path is None:
        # PyInstaller 的 __file__ 位于临时解包目录；业务文件取用户当前目录。
        xlsx_path = Path.cwd() / "content.xlsx"

    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        return _read_workbook(wb)
    finally:
        wb.close()


def _read_workbook(wb):
    ws = wb.active

    headers = [c.value for c in next(ws.iter_rows(min_row=1, max_row=1))]
    required = ["姓名", "文案数量", "服务产品", "主题", "受众客群", "下发日期", "邮箱", "prefix", "suffix"]
    if any(headers.count(key) != 1 for key in required):
        raise ValueError("表头须且仅须各含一列：" + "、".join(required))

    contents = []
    rows = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if not any(v is not None for v in row):
            continue  # 跳过空行

        d = dict(zip(headers, row))
        content = (
            f"写{d['文案数量']}条彩信文案，"
            f"{d['服务产品']}，"
            f"主题{d['主题']}，"
            f"受众{d['受众客群']}，"
            f"{d['下发日期']}日下发，"
            f"邮箱{d['邮箱']}，"
            f"prefix: {d['prefix']}，"
            f"suffix: {d['suffix']}"
        )
        contents.append(content)
        rows.append({"姓名": d.get("姓名"), "content": content})

    return contents, rows
