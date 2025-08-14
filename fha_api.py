# fha_api.py
# -*- coding: utf-8 -*-
"""
功能危险性分析 (Functional Hazard Analysis, FHA) API 模块 (专业级最终版)

核心职责:
本模块是FHA业务的完整后端实现，采用FastAPI构建。它提供了一套专业、统一且高性能的RESTful API接口，
旨在支持一个健壮、可扩展且用户体验优秀的前端应用。通过引入项目管理机制，实现了多任务/多用户的隔离操作。

设计理念:
- **模块化**: 作为独立的 APIRouter，可以无缝集成到任何 FastAPI 主应用中。
- **分层架构**: 清晰分离 API 路由、核心算法与数据模型 (Pydantic)。
- **健壮性**: 通过前置校验和详细的错误反馈，保证服务的稳定和可靠。
- **数据协定**: 使用 Pydantic 模型作为 API 的数据契约，提供自动校验和文档生成。
- **专业注释**: 遵循本文档的注释风格，提供详尽的解释，阐明设计意图和实现细节。
"""
import io
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional

import pandas as pd
from fastapi import (APIRouter, HTTPException, UploadFile, File, Query, Depends,
                     Body, Response, BackgroundTasks, status,Path)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


# ==============================================================================
# 1. 核心业务逻辑与数据模型 (Core Logic & Data Model)
# ==============================================================================

class FHA_Model:
    """
    FHA核心数据引擎 (FHA Core Data Engine)

    此类封装了所有与FHA数据相关的底层操作，使用Pandas DataFrame作为核心数据结构。
    它是所有API业务逻辑的数据基础，负责数据的增、删、改、查、导入、导出等。
    其设计旨在将数据操作逻辑与API路由层完全解耦。
    """
    # FHA表格的标准列定义，作为整个模块的数据结构基准，确保一致性
    TABLE_COLUMNS: List[str] = [
        '编号', '一级功能', '二级功能', '三级功能', '功能类型', '飞行阶段',
        '失效状态', '对于飞行器的影响', '对于地面/空域的影响', '对于地面控制组的影响',
        '危害性分类', '理由/备注',
    ]
    # 依据ARP4761/4754A标准定义的危害性分类等级
    ARP4761_CATEGORIES: List[str] = [
        "", "灾难的 (Catastrophic)", "危险的 (Hazardous)", "严重的 (Major)",
        "轻微的 (Minor)", "无安全影响 (No Safety Effect)"
    ]
    # 失效模式知识库，用于辅助前端进行引导式分析
    FAILURE_MODE_LIBRARY: Dict[str, List[str]] = {
        "通用": ["功能完全丧失", "功能间歇性工作", "功能性能下降", "功能非预期启动"],
        "传感器": ["持续输出错误信息", "输出数据冻结/卡死", "数据跳变/噪声过大", "输出数据延迟"],
        "数据传输": ["数据包丢失", "数据完整性破坏 (误码)", "通信中断"],
        "执行机构": ["无响应/卡死", "响应延迟/迟钝", "动作超调/不到位", "反向运动"],
        "电源": ["电压/电流异常", "供电中断"],
        "导航": ["定位精度下降", "航向错误", "速度信息错误"],
        "飞控算法": ["算法发散", "模式切换错误"]
    }

    def __init__(self):
        """初始化一个空的FHA项目实例。"""
        self.dataframe: pd.DataFrame = pd.DataFrame(columns=self.TABLE_COLUMNS)

    def get_dataframe(self) -> pd.DataFrame:
        """获取当前FHA数据的只读副本，防止外部代码直接修改内部状态，保证数据封装性。"""
        return self.dataframe.copy()

    def load_dataframe(self, df: pd.DataFrame):
        """
        从一个外部DataFrame加载数据，通常用于文件导入。
        此方法会覆盖当前所有数据，并重新建立索引和编号。
        """
        # reindex确保导入的列与标准列严格一致，fillna填充缺失值以避免后续操作出错
        self.dataframe = df.reindex(columns=self.TABLE_COLUMNS).fillna('')
        self.re_number_ids()

    def new_project(self):
        """清空当前所有数据，重置为一个全新的空白项目。"""
        self.dataframe = pd.DataFrame(columns=self.TABLE_COLUMNS)

    def add_fha_entries(self, entries_list: List[Dict[str, Any]]):
        """批量添加新的FHA条目，并自动重新编号。"""
        if not entries_list:
            return
        new_df = pd.DataFrame(entries_list).reindex(columns=self.TABLE_COLUMNS).fillna('')
        self.dataframe = pd.concat([self.dataframe, new_df], ignore_index=True)
        self.re_number_ids()

    def update_fha_entry(self, index: int, update_data: Dict[str, Any]):
        """根据行索引更新单条FHA记录的核心字段。"""
        if not (0 <= index < len(self.dataframe)):
            raise IndexError("行索引超出有效范围")
        for col, value in update_data.items():
            # '编号'由系统管理，不允许外部修改
            if col in self.dataframe.columns and col != '编号':
                self.dataframe.loc[index, col] = value

    def update_fha_entries_from_wizard(self, source_index: int, wizard_results: List[Dict[str, Any]]):
        """
        从引导式分析向导的结果更新FHA表。此操作是原子性的：用向导生成
        的多条新记录替换掉原始的单条记录。
        """
        if not (0 <= source_index < len(self.dataframe)):
            raise IndexError("源行索引超出有效范围")

        source_row = self.dataframe.loc[source_index].to_dict()
        new_entries = [self._create_wizard_entry(source_row, res) for res in wizard_results]

        df_before = self.dataframe.iloc[:source_index]
        df_after = self.dataframe.iloc[source_index + 1:]
        df_new = pd.DataFrame(new_entries, columns=self.TABLE_COLUMNS)

        self.dataframe = pd.concat([df_before, df_new, df_after], ignore_index=True)
        self.re_number_ids()

    def _create_wizard_entry(self, source: Dict, result: Dict) -> Dict:
        """辅助函数：基于原始行和向导结果创建一条完整的新记录。"""
        entry = source.copy()
        entry.update(result)
        return entry

    def delete_rows(self, indices: List[int]):
        """根据索引列表批量删除行，并自动重新编号。"""
        valid_indices = [i for i in indices if 0 <= i < len(self.dataframe)]
        if not valid_indices:
            return
        self.dataframe.drop(valid_indices, inplace=True)
        self.dataframe.reset_index(drop=True, inplace=True)
        self.re_number_ids()

    def re_number_ids(self):
        """重新生成所有行的'编号'，确保其在项目内始终保持连续性和唯一性。"""
        if self.dataframe.empty:
            return
        self.dataframe['编号'] = [f"FHA-{i + 1:03d}" for i in range(len(self.dataframe))]


# ==============================================================================
# 2. API 实现部分 (API Implementation)
# ==============================================================================

# --- 模块级变量与设置 ---
# 使用字典模拟内存数据库，用于存储多项目实例。Key为project_id。
# 在生产环境中，这可以被替换为Redis, MongoDB或关系型数据库。
projects_db: Dict[str, Dict[str, Any]] = {}
# 创建一个APIRouter实例，所有FHA相关的API都将注册到这里，便于模块化管理
router = APIRouter(
    prefix="/fha",
    tags=["FHA - 功能危险性分析"],
)


# --- 依赖注入 (Dependency Injection) ---
def get_project_model(project_id: str = Path(..., description="要操作的目标分析项目的唯一ID")) -> FHA_Model:
    """
    FastAPI依赖项：根据路径参数project_id，获取并返回对应的FHA_Model实例。
    这是实现多项目隔离操作的核心机制。如果项目不存在，则自动抛出404异常。
    """
    project = projects_db.get(project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"ID为 '{project_id}' 的分析项目不存在。")
    return project["model"]


# --- Pydantic 数据模型 (API Data Contract) ---
# Pydantic模型是定义API数据结构、进行自动数据校验和生成文档的关键
class ProjectInfo(BaseModel):
    """项目基本信息响应模型"""
    project_id: str = Field(..., description="由系统生成的项目唯一标识符 (UUID)")
    project_name: str = Field(..., description="用户定义的项目名称")
    created_at: datetime = Field(..., description="项目创建的时间戳")
    entry_count: int = Field(..., description="项目中包含的FHA条目总数")


class ProjectCreateRequest(BaseModel):
    """创建新项目时的请求体模型"""
    project_name: str = Field(..., min_length=1, max_length=100, description="新项目的名称，长度需在1到100之间")


class FHAEntry(BaseModel):
    """单个FHA条目的数据模型，用于API的请求和响应"""
    编号: Optional[str] = Field(None, description="系统生成的唯一编号，如 'FHA-001'")
    一级功能: str = Field(default="")
    二级功能: str = Field(default="")
    三级功能: str = Field(default="")
    功能类型: str = Field(default="")
    飞行阶段: str = Field(default="")
    失效状态: str = Field(default="")
    对于飞行器的影响: str = Field(default="")
    对于地面_空域的影响: str = Field(default="", alias="对于地面/空域的影响")
    对于地面控制组的影响: str = Field(default="")
    危害性分类: str = Field(default="", example="危险的 (Hazardous)")
    理由_备注: str = Field(default="", alias="理由/备注")

    class Config:
        populate_by_name = True  # 允许使用别名(alias)进行赋值


class PaginatedFHAEntries(BaseModel):
    """分页数据响应模型"""
    total_count: int = Field(..., description="符合查询条件的总记录数")
    entries: List[FHAEntry] = Field(..., description="当前页的FHA记录列表")


class FunctionalSkeletonEntry(BaseModel):
    """创建项目骨架时，单个功能条目的数据结构"""
    一级功能: str
    二级功能: Optional[str] = ""
    三级功能: Optional[str] = ""
    功能类型: str
    飞行阶段: str


class WizardResult(BaseModel):
    """引导式分析向导的单个分析结果"""
    失效状态: str
    对于飞行器的影响: str
    对于地面_空域的影响: str = Field(..., alias='对于地面/空域的影响')
    对于地面控制组的影响: str
    危害性分类: str
    理由_备注: str = Field(..., alias='理由/备注')

    class Config:
        populate_by_name = True


class WizardAnalysisRequest(BaseModel):
    """引导式分析的完整请求体"""
    source_index: int = Field(..., ge=0, description="待分析的原始行在表格中的索引（从0开始）")
    results: List[WizardResult] = Field(..., min_items=1, description="至少包含一个失效模式的分析结果列表")


class DefinitionsResponse(BaseModel):
    """API定义与常量的响应模型，用于消除IDE误报并提供清晰的文档"""
    failure_modes_library: Dict[str, List[str]] = Field(..., description="失效模式知识库，按功能类型组织")
    hazard_categories: List[str] = Field(..., description="依据ARP4761标准的危害性分类列表")


# ==============================================================================
# 3. API 接口 (Endpoints)
# ==============================================================================

# Section: 项目管理 (Project Management)
@router.post("/projects", response_model=ProjectInfo, status_code=status.HTTP_201_CREATED,
             summary="1. 创建一个新的FHA项目")
def create_project(req: ProjectCreateRequest):
    """
    创建一个新的FHA分析项目容器。系统将为其分配一个唯一的UUID作为项目ID，
    并初始化一个空的FHA数据模型。
    """
    project_id = str(uuid.uuid4())
    project_data = {"project_name": req.project_name, "model": FHA_Model(), "created_at": datetime.now()}
    projects_db[project_id] = project_data
    return ProjectInfo(project_id=project_id, **project_data, entry_count=0)


@router.get("/projects", response_model=List[ProjectInfo], summary="2. 列出所有可用的FHA项目")
def list_projects():
    """获取当前系统中所有FHA项目的列表及其基本信息。"""
    return [ProjectInfo(project_id=pid, entry_count=len(p["model"].get_dataframe()), **p) for pid, p in
            projects_db.items()]


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT, summary="3. 删除一个指定的FHA项目")
def delete_project(analysis_id: str = Path(..., description="要删除的分析项目的唯一ID。")):
    """根据项目ID，永久删除一个项目及其所有相关数据。"""
    if analysis_id not in projects_db:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在。")
    del projects_db[analysis_id]
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Section: 数据查看与操作 (Data Viewing & Operations)
@router.get("/{project_id}/entries", response_model=PaginatedFHAEntries,
            summary="4. 获取FHA数据 (支持分页、高级搜索与排序)")
def get_fha_data(
        model: FHA_Model = Depends(get_project_model),
        skip: int = Query(0, ge=0, description="分页: 跳过的记录数"),
        limit: int = Query(50, ge=1, le=200, description="分页: 每页的记录数"),
        search: Optional[str] = Query(None, description="在所有文本列中进行全局模糊搜索"),
        function: Optional[str] = Query(None, description="按功能名称(一级/二级/三级)进行模糊搜索"),
        hazard: Optional[str] = Query(None, description="按危害性分类进行精确筛选"),
        sort_by: str = Query('编号', description="用于排序的列名"),
        sort_asc: bool = Query(True, description="是否升序排序")
):
    """
    这是核心的数据查询接口，为前端数据表格提供强大的后端支持。
    它通过组合查询参数，实现了复杂的数据检索逻辑，以应对海量数据场景。
    """
    df = model.get_dataframe()
    if df.empty: return PaginatedFHAEntries(total_count=0, entries=[])

    # 1. 应用筛选条件
    if function:
        df = df[df['一级功能'].str.contains(function, case=False, na=False) |
                df['二级功能'].str.contains(function, case=False, na=False) |
                df['三级功能'].str.contains(function, case=False, na=False)]
    if hazard:
        df = df[df['危害性分类'] == hazard]
    if search:
        text_cols = df.select_dtypes(include=['object', 'string']).columns
        df = df[df[text_cols].apply(lambda r: r.str.contains(search, case=False, na=False).any(), axis=1)]

    total_count = len(df)

    # 2. 应用排序
    if sort_by in df.columns:
        df = df.sort_values(by=sort_by, ascending=sort_asc)

    # 3. 应用分页
    paginated_df = df.iloc[skip: skip + limit]
    # 显式地验证每一条从数据库/DataFrame来的记录
    validated_entries = [FHAEntry.model_validate(record) for record in paginated_df.to_dict('records')]
    return PaginatedFHAEntries(total_count=total_count, entries=validated_entries)


@router.put("/{project_id}/entries/{entry_index}", response_model=FHAEntry, summary="5. 更新单条FHA记录")
def update_fha_entry(
        entry_index: int,
        entry_data: FHAEntry,
        model: FHA_Model = Depends(get_project_model)
):
    """根据行索引，精确更新表格中的某一行数据。用于前端实现行内编辑功能。"""
    try:
        # exclude_unset=True 确保只使用请求中明确提供的字段进行更新
        update_dict = entry_data.model_dump(by_alias=True, exclude_unset=True)
        model.update_fha_entry(entry_index, update_dict)
        updated_record = model.get_dataframe().iloc[entry_index].to_dict()
        return FHAEntry.model_validate(updated_record)
    except IndexError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"索引为 {entry_index} 的记录不存在。")


# Section: 核心业务流程 (Core Business Workflows)
@router.post("/{project_id}/skeleton", summary="6. 基于功能架构生成项目骨架")
def create_project_skeleton(entries: List[FunctionalSkeletonEntry], model: FHA_Model = Depends(get_project_model)):
    """
    对应于桌面版的“功能架构与任务剖析”向导。接收一个功能列表，清空当前项目并生成新的FHA分析框架。
    """
    model.new_project()
    model.add_fha_entries([e.model_dump() for e in entries])
    return {"message": "项目框架已成功生成", "total_entries": len(model.get_dataframe())}


@router.post("/{project_id}/wizard/analyze", summary="7. 提交引导式分析向导的结果")
def wizard_analyze(request: WizardAnalysisRequest, model: FHA_Model = Depends(get_project_model)):
    """
    对应于桌面版的“引导式失效分析向导”。接收向导的最终分析结果，并原子性地更新FHA表格。
    """
    try:
        results_dict = [r.model_dump(by_alias=True) for r in request.results]
        model.update_fha_entries_from_wizard(request.source_index, results_dict)
        return {"message": "分析完成，表格已更新。"}
    except IndexError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f"源索引 {request.source_index} 无效或不存在。")


# Section: 文件处理与后台任务 (File Handling & Background Tasks)
@router.post("/{project_id}/import", summary="8. 异步导入Excel文件")
async def import_fha_table(
        background_tasks: BackgroundTasks,
        file: UploadFile = File(..., description="标准的FHA格式Excel文件 (.xlsx, .xls)"),
        model: FHA_Model = Depends(get_project_model)
):
    """
    实现大文件的异步上传和处理。API会立即返回，并在后台处理导入任务，避免长时间等待导致请求超时，提升用户体验。
    """
    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="文件格式不支持，请上传 .xlsx 或 .xls 文件。")

    contents = await file.read()

    def process_import(data: bytes, fha_model: FHA_Model):
        """后台执行的导入任务，包含独立的异常处理。"""
        try:
            df = pd.read_excel(io.BytesIO(data), engine='openpyxl')
            fha_model.load_dataframe(df)
            # 在生产环境中，此处可以集成WebSocket或邮件通知用户导入成功
            print(f"后台导入任务成功完成。")
        except Exception as e:
            # 此处应有更完善的错误日志和通知机制
            print(f"后台导入任务失败: {e}")

    background_tasks.add_task(process_import, contents, model)
    return {"message": "文件上传成功，已在后台开始导入。请稍后刷新查看结果。"}


@router.get("/{project_id}/export", summary="9. 将当前FHA数据导出为Excel文件")
async def export_fha_excel(model: FHA_Model = Depends(get_project_model)):
    """将项目中的所有FHA数据导出为一个带有时间戳、格式化的Excel文件。"""
    df = model.get_dataframe()
    if df.empty:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目中没有可导出的数据。")

    output = io.BytesIO()
    df.to_excel(output, index=False, engine='openpyxl')
    output.seek(0)

    return Response(
        content=output.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=fha_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"}
    )


# Section: 配置与仪表盘 (Configuration & Dashboard)
@router.get("/definitions", response_model=DefinitionsResponse, summary="10. 获取FHA相关的预定义常量")
def get_definitions():
    """为前端提供渲染UI所需的预定义数据，如各种下拉框的选项。"""
    return DefinitionsResponse(
        failure_modes_library=FHA_Model.FAILURE_MODE_LIBRARY,
        hazard_categories=FHA_Model.ARP4761_CATEGORIES
    )


@router.get("/{project_id}/dashboard", summary="11. 获取增强版仪表盘的聚合数据")
def get_dashboard_data(model: FHA_Model = Depends(get_project_model)):
    """
    后端的核心分析功能之一。它对整个FHA数据进行深度聚合和计算，为前端仪表盘提供所有需要的数据，
    包括KPIs、风险矩阵和智能摘要，前端只需负责渲染。
    """
    df = model.get_dataframe()
    if df.empty:
        # 使用 204 No Content 状态码表示请求成功但无数据返回
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    analyzed_df = df[df['失效状态'].fillna('') != '']
    total_items = len(analyzed_df)
    hazard_counts = analyzed_df['危害性分类'].value_counts()
    kpis = {
        "total_items": total_items,
        "completion_rate": total_items / len(df) if len(df) > 0 else 0,
        "catastrophic_count": int(hazard_counts.get("灾难的 (Catastrophic)", 0)),
        "hazardous_count": int(hazard_counts.get("危险的 (Hazardous)", 0)),
        "major_count": int(hazard_counts.get("严重的 (Major)", 0)),
    }

    cross_tab_data = {}
    summary_text = "暂无已完成分析的条目，无法生成摘要。"
    df_matrix = df[(df['一级功能'].fillna('') != '') & (df['危害性分类'].fillna('') != '')]
    if not df_matrix.empty:
        cross_tab = pd.crosstab(df_matrix['一级功能'], df_matrix['危害性分类'])
        ordered_cols = [c for c in FHA_Model.ARP4761_CATEGORIES if c in cross_tab.columns and c]
        cross_tab = cross_tab.reindex(columns=ordered_cols, fill_value=0)
        cross_tab_data = {"index": cross_tab.index.tolist(), "columns": [c.split(' ')[0] for c in cross_tab.columns],
                          "data": cross_tab.values.tolist()}

        high_risk_items = df_matrix[df_matrix['危害性分类'].isin(["灾难的 (Catastrophic)", "危险的 (Hazardous)"])]
        summary_text = f"当前共识别出 {len(high_risk_items)} 项高风险条目（灾难级或危险级）。\n"
        if not cross_tab.empty:
            high_risk_cols = [c for c in ["灾难的 (Catastrophic)", "危险的 (Hazardous)"] if c in cross_tab.columns]
            if high_risk_cols:
                top_func = cross_tab[high_risk_cols].sum(axis=1).idxmax()
                top_cat = int(cross_tab.loc[
                                  top_func, "灾难的 (Catastrophic)"]) if "灾难的 (Catastrophic)" in cross_tab.columns else 0
                top_haz = int(
                    cross_tab.loc[top_func, "危险的 (Hazardous)"]) if "危险的 (Hazardous)" in cross_tab.columns else 0
                summary_text += f"核心关注点：风险主要集中在 “{top_func}” 系统，其中包含 {top_cat} 个“灾难级”和 {top_haz} 个“危险级”风险。\n行动建议：请优先审查此模块的安全性设计。"

    sunburst_data = {"name": "风险分布", "children": []}
    df_sunburst = df_matrix[df_matrix['危害性分类'] != '无安全影响 (No Safety Effect)']
    if not df_sunburst.empty:
        data = df_sunburst.groupby(['一级功能', '危害性分类']).size().reset_index(name='size')
        for func, group in data.groupby('一级功能'):
            children = [{"name": row['危害性分类'], "value": int(row['size'])} for _, row in group.iterrows()]
            sunburst_data["children"].append({"name": func, "children": children})

    return {
        "kpis": kpis,
        "cross_analysis": {"matrix": cross_tab_data, "summary_text": summary_text},
        "sunburst_data": sunburst_data
    }