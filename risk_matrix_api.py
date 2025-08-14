# risk_matrix_api.py
# -*- coding: utf-8 -*-
"""
风险矩阵 (Risk Matrix) API 模块

核心职责:
本模块封装了所有与风险矩阵相关的业务逻辑与API接口，允许用户:
1.  以资源化的方式获取和更新风险评估模型。
2.  通过 API 直接提交 JSON 数据来修改概率、后果和风险等级的完整配置。
3.  根据当前模型，对单一风险事件进行评估。
4.  获取用于前端 UI 渲染的完整可视化矩阵数据。

设计理念:
- 模块化: 作为独立的 APIRouter，可以无缝集成到任何 FastAPI 主应用中。
- 分层架构: 清晰分离 API 路由层、业务逻辑服务层 (Service) 和数据模型层 (Pydantic)。
- 依赖注入: 利用 FastAPI 的依赖注入系统来解耦业务逻辑与 API 调用，保证业务逻辑的可测试性和复用性。
- 数据协定: 使用 Pydantic 模型作为 API 和业务逻辑之间的数据契约，提供强大的自动数据校验和清晰的 API 文档。
"""

# ==============================================================================
# 1. 核心依赖导入
#    (Core Dependency Imports)
# ==============================================================================
from fastapi import APIRouter, HTTPException, Depends, Body
from pydantic import BaseModel, Field
from typing import Dict, List, Any


# ==============================================================================
# 2. Pydantic 数据模型 (API 的数据契约)
#    (Pydantic Data Models - The API's Data Contract)
# ==============================================================================

class RiskLevel(BaseModel):
    """
    定义单个风险等级的结构。
    每个风险等级由一个名称和一个数值阈值组成。
    """
    name: str = Field(..., description="风险等级的名称，例如 '高风险'。", example="高风险")
    threshold: int = Field(..., description="该等级所覆盖的最高风险值（包含此值）。", example=15)

class RiskModel(BaseModel):
    """
    定义完整的风险评估模型。
    这个模型是整个模块配置的核心，是 API 进行读取和更新操作的唯一数据结构。
    """
    probability: Dict[str, int] = Field(
        ...,
        description="概率等级及其对应的数值。键为等级名称，值为其量化分数。",
        example={"极少发生": 1, "很少发生": 2, "偶尔发生": 3}
    )
    severity: Dict[str, int] = Field(
        ...,
        description="后果等级及其对应的数值。键为等级名称，值为其量化分数。",
        example={"轻微": 1, "轻度": 2, "严重": 3}
    )
    levels: List[RiskLevel] = Field(
        ...,
        description="风险等级划分标准的列表。程序会自动根据阈值进行内部排序。",
        example=[
            {"name": "低风险", "threshold": 4},
            {"name": "中风险", "threshold": 9},
            {"name": "高风险", "threshold": 15},
            {"name": "极高风险", "threshold": 999}
        ]
    )

class RiskAssessmentRequest(BaseModel):
    """定义单点风险评估的请求体结构。"""
    probability: str = Field(..., description="概率等级的名称，必须与当前配置中的名称完全匹配。", example="偶尔发生")
    severity: str = Field(..., description="后果等级的名称，必须与当前配置中的名称完全匹配。", example="严重")

class RiskAssessmentResponse(BaseModel):
    """定义单点风险评估的响应体结构。"""
    risk_value: int = Field(..., description="根据“概率 * 后果”计算出的风险值。")
    risk_level: str = Field(..., description="根据风险值和等级阈值评估出的风险等级。")

class MatrixCell(BaseModel):
    """定义可视化矩阵中单个单元格的数据结构。"""
    probability: str = Field(..., description="该单元格对应的概率等级名称。")
    severity: str = Field(..., description="该单元格对应的后果等级名称。")
    risk_value: int = Field(..., description="该单元格计算出的风险值。")
    risk_level: str = Field(..., description="该单元格评估出的风险等级。")

class MatrixVisualizationResponse(BaseModel):
    """定义可视化矩阵的完整响应数据结构，用于前端渲染。"""
    probability_axis: List[str] = Field(..., description="矩阵的概率坐标轴（通常作为行标题），按风险值升序排列。")
    severity_axis: List[str] = Field(..., description="矩阵的后果坐标轴（通常作为列标题），按风险值升序排列。")
    matrix_data: List[List[MatrixCell]] = Field(..., description="二维矩阵数据，每个内部列表代表一行。")


# ==============================================================================
# 3. 业务逻辑服务层
#    (Business Logic Service Layer)
# ==============================================================================

class RiskMatrixService:
    """
    风险矩阵核心业务逻辑服务类。
    此类封装了所有与风险模型相关的计算逻辑，与 FastAPI 的路由层完全解耦。
    它通过依赖注入在 API 调用时被实例化，确保每次请求都使用最新的风险模型配置。
    """
    def __init__(self, risk_model: RiskModel):
        """
        初始化服务实例。

        Args:
            risk_model (RiskModel): 一个完整的、经过验证的风险评估模型实例。
        """
        self.model = risk_model
        # 性能优化：在实例化时，预先对风险等级按阈值进行排序。
        # 这使得在后续的等级判断中，可以进行高效的查找，而无需每次都重新排序。
        self.sorted_levels = sorted(self.model.levels, key=lambda x: x.threshold)

    def calculate_risk_value(self, prob_name: str, sev_name: str) -> int:
        """
        根据概率和后果的文本名称，计算其风险值。

        Args:
            prob_name (str): 概率等级的名称。
            sev_name (str): 后果等级的名称。

        Raises:
            ValueError: 如果提供的概率或后果名称在当前模型中不存在。

        Returns:
            int: 计算出的风险值 (概率分 * 后果分)。
        """
        if prob_name not in self.model.probability or sev_name not in self.model.severity:
            # 抛出业务逻辑层面的错误。这个错误将在 API 层被捕获，并转换为对客户端友好的 HTTP 400 错误。
            raise ValueError("提供的概率或后果等级在当前配置中不存在。")
        prob_val = self.model.probability[prob_name]
        sev_val = self.model.severity[sev_name]
        return prob_val * sev_val

    def determine_risk_level(self, risk_value: int) -> str:
        """
        根据给定的风险值，从已排序的等级列表中确定其所属的风险等级。

        Args:
            risk_value (int): 要评估的风险值。

        Returns:
            str: 对应的风险等级名称。
        """
        for level in self.sorted_levels:
            if risk_value <= level.threshold:
                return level.name
        # 如果风险值超过了所有定义的阈值，返回最后一个（即阈值最高的）等级的名称。
        # 这是一个安全的回退策略，确保总能返回一个有效的等级。
        return self.sorted_levels[-1].name if self.sorted_levels else "未知风险"

    def get_visualization_data(self) -> MatrixVisualizationResponse:
        """
        生成用于前端 UI 展示的完整可视化矩阵数据。

        Returns:
            MatrixVisualizationResponse: 包含了坐标轴和二维矩阵数据的完整对象。
        """
        prob_map = self.model.probability
        sev_map = self.model.severity

        # 为了确保矩阵坐标轴的顺序是固定且有意义的，我们根据其数值（而不是名称）进行排序。
        prob_axis = sorted(prob_map.keys(), key=prob_map.get)
        sev_axis = sorted(sev_map.keys(), key=sev_map.get)

        matrix = []
        for prob_name in prob_axis:
            row_data = []
            for sev_name in sev_axis:
                risk_val = self.calculate_risk_value(prob_name, sev_name)
                risk_lvl = self.determine_risk_level(risk_val)
                row_data.append(MatrixCell(
                    probability=prob_name,
                    severity=sev_name,
                    risk_value=risk_val,
                    risk_level=risk_lvl
                ))
            matrix.append(row_data)

        return MatrixVisualizationResponse(
            probability_axis=prob_axis,
            severity_axis=sev_axis,
            matrix_data=matrix
        )


# ==============================================================================
# 4. 全局实例与依赖注入管理
#    (Global Instance and Dependency Injection Management)
# ==============================================================================

# 模块级的全局变量，用于存储系统当前正在使用的风险模型配置。
# 在生产环境中，这可能会被替换为从配置服务或数据库中加载的配置。
# 此处使用 RiskModel 进行实例化，以确保初始配置的规范性和有效性。
current_risk_model: RiskModel = RiskModel(
    probability={"极少发生": 1, "很少发生": 2, "偶尔发生": 3, "有时发生": 4, "经常发生": 5},
    severity={"轻微": 1, "轻度": 2, "严重": 3, "灾难": 4},
    levels=[
        RiskLevel(name="低风险", threshold=4),
        RiskLevel(name="中风险", threshold=9),
        RiskLevel(name="高风险", threshold=15),
        RiskLevel(name="极高风险", threshold=999) # 使用一个足够大的数作为极高风险的开放式上限
    ]
)

def get_risk_matrix_service() -> RiskMatrixService:
    """
    FastAPI 依赖注入函数 (Dependency Provider)。

    当 API 路径函数声明需要 RiskMatrixService 时，FastAPI 会调用此函数。
    此函数会创建一个使用当前 `current_risk_model` 全局配置的服务实例，
    并将其传递（注入）给路径函数。这完美地实现了逻辑与配置的分离。

    Returns:
        RiskMatrixService: 一个配置了当前最新风险模型的服务实例。
    """
    return RiskMatrixService(current_risk_model)


# ==============================================================================
# 5. API 路由器定义
#    (API Router Definition)
# ==============================================================================

# 创建一个路由器实例，用于组织所有与风险矩阵相关的API端点。
router = APIRouter(
    prefix="/risk-matrix",      # 为此路由下的所有端点路径统一添加 `/risk-matrix` 前缀。
    tags=["风险矩阵 (Risk Matrix)"] # 在OpenAPI文档中，将这些端点归类到 "风险矩阵 (Risk Matrix)" 标签下。
)

# --------------------------------------------------------------------------
# Endpoint: /model (GET) - 获取当前模型
# --------------------------------------------------------------------------
@router.get(
    "/model",
    response_model=RiskModel,
    summary="1. 获取当前风险模型配置",
    description="返回当前系统中正在使用的完整风险评估模型。前端应首先调用此接口来获取数据，以填充配置界面供用户查看或修改。"
)
def get_current_risk_model() -> RiskModel:
    """提供对当前风险模型配置的只读访问。"""
    return current_risk_model

# --------------------------------------------------------------------------
# Endpoint: /model (PUT) - 更新模型
# --------------------------------------------------------------------------
@router.put(
    "/model",
    response_model=RiskModel,
    summary="2. 通过JSON数据更新整个风险模型",
    description="提交一个完整的风险模型JSON对象来更新系统配置。此操作将**完全替换**现有模型，请确保提交的数据是完整的。",
    responses={
        200: {"description": "风险模型配置已成功更新。"},
        422: {"description": "请求体中的数据格式或内容无效（例如字段缺失、类型错误）。"}
    }
)
def update_risk_model(
    new_model: RiskModel = Body(..., description="符合RiskModel结构的完整风险模型JSON对象。")
) -> RiskModel:
    """
    通过接收一个完整的 RiskModel JSON 对象来原子化地更新全局风险模型。
    FastAPI 会自动使用请求体来验证和实例化 `new_model`，如果验证失败将自动返回 422 错误。
    """
    global current_risk_model
    # 使用 .copy(deep=True) 确保创建的是一个全新的数据副本，切断与任何旧引用的联系。
    current_risk_model = new_model.copy(deep=True)
    # 返回更新后的模型，以便客户端可以确认修改已生效，并展示最新的配置状态。
    return current_risk_model

# --------------------------------------------------------------------------
# Endpoint: /assessment (POST) - 执行评估
# --------------------------------------------------------------------------
@router.post(
    "/assessment",
    response_model=RiskAssessmentResponse,
    summary="3. 执行单点风险评估",
    description="根据当前配置的风险模型，对给定的单一概率和后果等级组合进行风险评估，返回其风险值和风险等级。"
)
def assess_risk(
    request: RiskAssessmentResponse,
    # 依赖注入：FastAPI 将调用 get_risk_matrix_service() 并将返回值赋给 service 参数。
    service: RiskMatrixService = Depends(get_risk_matrix_service)
) -> RiskAssessmentResponse:
    """
    处理单点风险评估请求。
    此函数自身不包含任何计算逻辑，而是将工作完全委托给通过依赖注入获得的 `RiskMatrixService` 实例。
    """
    try:
        risk_value = service.calculate_risk_value(request.probability, request.severity)
        risk_level = service.determine_risk_level(risk_value)
        return RiskAssessmentResponse(risk_value=risk_value, risk_level=risk_level)
    except ValueError as e:
        # 将业务逻辑层抛出的可预知错误 (ValueError)，优雅地转化为对客户端友好的 HTTP 400 错误。
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        # 捕获所有其他意外的服务器端错误，防止敏感信息泄露。
        raise HTTPException(
            status_code=500, # HTTP 500 Internal Server Error
            detail=f"执行评估时发生意外的服务器错误: {str(e)}"
        )

# --------------------------------------------------------------------------
# Endpoint: /visualization (GET) - 获取可视化数据
# --------------------------------------------------------------------------
@router.get(
    "/visualization",
    response_model=MatrixVisualizationResponse,
    summary="4. 获取用于前端渲染的完整矩阵数据",
    description="获取一个二维数组结构的数据以及对应的坐标轴信息，用于在前端界面上渲染出完整的风险矩阵图。"
)
def get_matrix_visualization(
    service: RiskMatrixService = Depends(get_risk_matrix_service)
) -> MatrixVisualizationResponse:
    """
    处理获取可视化矩阵数据的请求。
    同样，将所有的数据生成工作委托给 `RiskMatrixService`。
    """
    try:
        return service.get_visualization_data()
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"生成可视化数据时发生意外的服务器错误: {str(e)}"
        )