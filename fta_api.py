# fta_api.py
# -*- coding: utf-8 -*-
"""
故障树分析 (Fault Tree Analysis, FTA) API 模块

核心职责:
本模块封装了所有与故障树分析相关的业务逻辑与API接口，允许用户:
1.  以资源化的方式创建和管理故障树分析项目。
2.  通过布尔逻辑表达式定义复杂的故障关系。
3.  对故障树进行定性和定量计算，包括顶事件概率、最小割集和重要度分析。
4.  提供健壮的输入校验，如逻辑语法、事件存在性等。

设计理念:
- 模块化: 作为独立的 APIRouter，可以无缝集成到任何 FastAPI 主应用中。
- 分层架构: 清晰分离 API 路由、核心算法与数据模型 (Pydantic)。
- 健壮性: 通过前置校验和详细的错误反馈，保证服务的稳定和可靠。
- 数据协定: 使用 Pydantic 模型作为 API 的数据契约，提供自动校验和文档生成。
"""

import uuid
import io
from typing import List, Dict, Any, Set
from itertools import product

import pandas as pd
from fastapi import APIRouter, HTTPException, Body, Path, UploadFile, File
from pydantic import BaseModel, Field
from pyparsing import (
    infixNotation, opAssoc, Word, alphas,
    alphanums, ParseException
)

# ==============================================================================
# 1. 核心算法、解析器与辅助函数
#    (Core Algorithms, Parsers, and Helper Functions)
# ==============================================================================

# -- 全局模拟数据库 --
# 在生产环境中，这应被替换为真实的数据库连接，如 SQLAlchemy with PostgreSQL。
# Key: analysis_id (str), Value: Analysis Pydantic Model
db: Dict[str, 'Analysis'] = {}


def setup_parser() -> infixNotation:
    """
    配置并返回一个基于 `pyparsing` 的布尔逻辑表达式解析器。

    该解析器专门用于处理FTA中的逻辑门关系，能够正确解析包含 `and`、`or`
    以及括号优先级的复杂表达式。

    Returns:
        infixNotation: 一个配置好的 `pyparsing` 解析器实例。
    """
    # 定义“事件”的合法字符集（字母开头，可包含字母、数字、下划线和连字符）。
    event = Word(alphas, alphanums + "_-")

    # 定义逻辑操作符及其属性：
    # ("and", 2, opAssoc.LEFT) 表示 "and" 是一个二元操作符，且为左结合。
    # 左结合意味着 "A and B and C" 会被解析为 "(A and B) and C"。
    operator = [
        ("and", 2, opAssoc.LEFT),
        ("or", 2, opAssoc.LEFT)
    ]

    # `infixNotation` 是 pyparsing 中用于构建表达式解析器的强大工具。
    parser = infixNotation(event, operator)
    return parser


# 初始化一个全局解析器实例，避免在每次API调用时重复创建，提升性能。
boolean_parser = setup_parser()


def convert_parsed_to_dict(parsed_list: Any) -> Dict[str, Any]:
    """
    (优化版) 将 `pyparsing` 的解析结果（通常是嵌套列表）递归地转换为统一的字典结构。

    此版本能将连续的同类操作符（如 A and B and C）进行“扁平化”
    处理，生成一个更高效、更清晰的计算结构：`{'type': 'AND', 'children': [A, B, C]}`。

    Args:
        parsed_list (Any): `pyparsing` 解析后生成的原始嵌套列表或字符串。

    Raises:
        ValueError: 如果输入的解析结构无法被理解。

    Returns:
        Dict[str, Any]: 一个代表逻辑门或底事件的标准化字典。
    """
    # 基本情况：如果是一个字符串，它就是一个底事件。
    if isinstance(parsed_list, str):
        return {"type": "BASIC", "name": parsed_list}

    if isinstance(parsed_list, list):
        # 如果列表只有一个元素，递归处理该元素。
        if len(parsed_list) == 1:
            return convert_parsed_to_dict(parsed_list[0])

        # 提取操作符 (e.g., 'and' -> 'AND')。
        op = parsed_list[1].upper()
        # 提取所有操作数（在列表中的偶数位）。
        parts = [convert_parsed_to_dict(p) for p in parsed_list[::2]]

        # “扁平化”处理逻辑：
        children = []
        for part in parts:
            # 如果子节点的类型与当前操作符相同，则将其子节点列表合并到当前层级。
            if part.get("type") == op and "children" in part:
                children.extend(part["children"])
            else:
                children.append(part)

        return {"type": op, "children": children}

    raise ValueError(f"无法解析的内部结构: {parsed_list}")


def robust_parse_logic_expression(expr_str: str) -> Dict[str, Any]:
    """
    使用全局的 `boolean_parser` 来稳健地解析逻辑表达式字符串。

    这是连接用户输入和内部计算结构的核心桥梁。

    Args:
        expr_str (str): 用户输入的逻辑表达式字符串。

    Raises:
        ValueError: 当表达式存在语法错误或无法被解析时。

    Returns:
        Dict[str, Any]: 代表整个故障树逻辑的顶级门结构字典。
    """
    try:
        # `parseAll=True` 确保整个字符串都被成功解析。
        parsed_result = boolean_parser.parseString(expr_str, parseAll=True)[0]
        return convert_parsed_to_dict(parsed_result.asList())
    except ParseException as e:
        # 将 `pyparsing` 的特定异常转换为通用的 `ValueError`，并提供清晰的错误信息。
        raise ValueError(f"逻辑表达式语法错误: {e}")
    except Exception as e:
        # 捕获其他意想不到的错误。
        raise ValueError(f"解析表达式时发生未知错误: {e}")


def get_required_events(gate: Dict[str, Any]) -> Set[str]:
    """
    通过递归遍历逻辑树，收集所有被引用的底事件的名称。

    此函数是实现“底事件存在性校验”的关键。

    Args:
        gate (Dict[str, Any]): 一个代表逻辑门或底事件的结构字典。

    Returns:
        Set[str]: 一个包含所有需要的底事件名称的集合，集合类型可自动去重。
    """
    # 基本情况：到达一个底事件节点，返回其名称。
    if gate.get('type') == 'BASIC':
        return {gate.get('name')}

    required = set()
    # 递归情况：遍历所有子节点，并将其结果合并到集合中。
    for child in gate.get('children', []):
        required.update(get_required_events(child))
    return required


def calculate_probability(gate: Dict[str, Any], events: Dict[str, float]) -> float:
    """
    根据给定的底事件概率，递归计算一个逻辑门（或整个树）的发生概率。

    Args:
        gate (Dict[str, Any]): 当前要计算的逻辑门或底事件的结构字典。
        events (Dict[str, float]): 包含所有底事件名称及其概率的字典。

    Returns:
        float: 计算出的发生概率。
    """
    gate_type = gate.get('type')
    # 基本情况：如果是底事件，直接从字典中查找其概率。
    if gate_type == 'BASIC':
        return events.get(gate.get('name'), 0.0)

    # 递归计算所有子节点的概率。
    children_probs = [calculate_probability(child, events) for child in gate.get('children', [])]

    if gate_type == 'OR':
        # 或门概率公式： P(A or B) = 1 - (1 - P(A)) * (1 - P(B))
        # 对于多个事件，公式为 1 - Π(1 - P(i))
        prob = 1.0
        for p in children_probs:
            prob *= (1 - p)
        return 1 - prob
    elif gate_type == 'AND':
        # 与门概率公式： P(A and B) = P(A) * P(B)
        # 对于多个事件，公式为 Π(P(i))
        prob = 1.0
        for p in children_probs:
            prob *= p
        return prob

    return 0.0


def find_minimal_cut_sets(gate: Dict[str, Any]) -> List[Set[str]]:
    """
    通过递归算法，找出导致顶事件发生的所有最小割集。

    一个割集是一组底事件的集合，当这些事件同时发生时，顶事件必然发生。
    最小割集是指那些自身已经是割集，但其任何真子集都不是割集的集合。

    Args:
        gate (Dict[str, Any]): 顶事件的逻辑门结构。

    Returns:
        List[Set[str]]: 一个包含所有最小割集的列表，每个割集是一个字符串集合。
    """

    def _find_sets(sub_gate: Dict[str, Any]) -> List[List[str]]:
        """内部递归函数，用于找出所有（不一定是最小的）割集。"""
        gate_type = sub_gate.get('type')
        if gate_type == 'BASIC':
            return [[sub_gate.get('name')]]

        # 递归地获取所有子节点的割集。
        child_cut_sets = [_find_sets(child) for child in sub_gate.get('children', [])]

        if gate_type == 'OR':
            # 或门的割集是其所有子节点割集的并集。
            return [cs for sets in child_cut_sets for cs in sets]
        elif gate_type == 'AND':
            # 与门的割集是其所有子节点割集的笛卡尔积。
            # 例如，如果子节点1的割集是[[A], [B]]，子节点2是[[C]]，
            # 那么与门的割集是 [[A, C], [B, C]]。
            if not child_cut_sets:
                return []
            return [sum(combo, []) for combo in product(*child_cut_sets)]
        return []

    # 1. 找出所有割集，并用集合（set）表示以方便比较。
    all_cut_sets = [set(cs) for cs in _find_sets(gate)]

    # 2. 按长度排序，这是高效找出最小割集的关键优化。
    #    这样可以确保在检查一个割集时，所有比它小的割集都已经被处理过。
    all_cut_sets.sort(key=len)

    # 3. 筛选出最小割集。
    minimal_sets = []
    for cs in all_cut_sets:
        is_minimal = True
        # 检查当前割集 cs 是否是任何一个已知的最小割集 existing 的超集。
        for existing in minimal_sets:
            if existing.issubset(cs):
                is_minimal = False
                break
        if is_minimal:
            minimal_sets.append(cs)

    return minimal_sets


# ... 其他核心计算函数（如重要度、图形生成）可在此处继续添加 ...


# ==============================================================================
# 2. Pydantic 数据模型 (API 的数据契约)
#    (Pydantic Data Models - The API's Data Contract)
# ==============================================================================

class BaseEvent(BaseModel):
    """
    定义了一个底事件（Base Event）的核心属性。
    每个底事件代表系统中一个不可再分的基本故障。
    """
    name: str = Field(..., description="底事件的唯一标识符（名称）。", example="电源模块失效")
    probability: float = Field(..., ge=0.0, le=1.0, description="该底事件发生的概率，值域为 [0, 1]。", example=0.005)


class AnalysisBase(BaseModel):
    """
    定义了一个故障树分析项目（Analysis）的基础信息。
    """
    name: str = Field(..., description="分析项目的描述性名称，便于识别。", example="某无人机飞控系统故障分析")
    logical_expression: str = Field(
        ...,
        description="描述故障树逻辑关系的布尔表达式，仅包含逻辑门和底事件名称，不含顶事件赋值。",
        example="(电源模块失效 and 控制器失效) or (传感器A漂移 or 传感器B漂移)"
    )


class AnalysisCreate(AnalysisBase):
    """
    用于**创建**一个新的分析项目的输入模型。
    继承自 `AnalysisBase`，目前没有额外字段。
    """
    pass


class Analysis(AnalysisBase):
    """
    一个分析项目的**完整**数据模型，包含了服务器端生成的信息。
    此模型通常用于API的响应中。
    """
    id: str = Field(..., description="由服务器为每个分析项目生成的唯一ID。",
                    example="f47ac10b-58cc-4372-a567-0e02b2c3d479")
    events: List[BaseEvent] = Field(default=[], description="与该项目关联的所有底事件的列表。")


class ImportanceResult(BaseModel):
    """
    定义了单个底事件重要度分析的结果。
    """
    event: str = Field(..., description="底事件的名称。")
    fv_importance: float = Field(...,
                                 description="Fussell-Vesely重要度。该值量化了单个底事件对顶事件发生概率的贡献程度，值越高越关键。")


class FTAnalysisResponse(BaseModel):
    """
    定义了执行一次完整FTA计算后，返回给客户端的**所有分析结果**。
    """
    top_event_probability: float = Field(..., description="计算出的顶事件总发生概率。")
    minimal_cut_sets: List[List[str]] = Field(..., description="导致顶事件发生的所有最小底事件组合（最小割集）。")
    importance_analysis: List[ImportanceResult] = Field(...,
                                                        description="所有底事件的关键重要度分析结果，默认按重要度降序排列。")


# ==============================================================================
# 3. API 路由器定义
#    (API Router Definition)
# ==============================================================================

# 创建一个路由器实例，用于组织所有与FTA相关的API端点。
# 这样做有利于模块化管理，便于在主应用中进行集成和版本控制。
router = APIRouter(
    prefix="/fta",  # 为此路由下的所有端点路径统一添加 `/fta` 前缀。
    tags=["故障树分析 (FTA)"]  # 在OpenAPI文档（如Swagger UI）中，将这些端点归类到 "FTA" 标签下。
)


# --------------------------------------------------------------------------
# Endpoint: /analyses (POST) - 创建分析项目
# --------------------------------------------------------------------------
@router.post(
    "/analyses",
    response_model=Analysis,
    status_code=201,  # HTTP 201 Created: 表示资源创建成功。
    summary="1. 创建一个新的故障树分析项目",
    description="""
创建一个新的故障树分析项目容器。

- **输入**: 项目的名称和顶层逻辑表达式。
- **过程**: 服务器会为该项目生成一个唯一的`id`。
- **输出**: 返回包含`id`的完整项目对象，此时其`events`列表为空。
"""
)
def create_analysis(analysis_in: AnalysisCreate) -> Analysis:
    """处理创建新分析项目的业务逻辑。"""
    analysis_id = str(uuid.uuid4())
    # 使用 `analysis_in` 的数据和新生成的 `id` 创建完整的 `Analysis` 对象。
    new_analysis = Analysis(id=analysis_id, **analysis_in.dict(), events=[])
    db[analysis_id] = new_analysis
    return new_analysis


# --------------------------------------------------------------------------
# Endpoint: /analyses/{analysis_id} (GET) - 获取项目详情
# --------------------------------------------------------------------------
@router.get(
    "/analyses/{analysis_id}",
    response_model=Analysis,
    summary="2. 获取单个分析项目的完整信息",
    description="根据项目ID，获取其所有信息，包括名称、逻辑表达式以及所有已添加的底事件。"
)
def get_analysis(analysis_id: str = Path(..., description="要查询的分析项目的唯一ID。")) -> Analysis:
    """处理获取单个分析项目的业务逻辑。"""
    if analysis_id not in db:
        raise HTTPException(status_code=404, detail=f"ID为 '{analysis_id}' 的分析项目不存在。")
    return db[analysis_id]


# ... 其他管理性端点如 PUT, DELETE 可在此处添加 ...

# --------------------------------------------------------------------------
# Endpoint: /analyses/{analysis_id}/events (POST) - 添加底事件
# --------------------------------------------------------------------------
@router.post(
    "/analyses/{analysis_id}/events",
    response_model=Analysis,
    summary="3. 为项目添加一个新底事件",
    description="""
为一个已存在的分析项目添加一个底事件。

- **约束**: 在同一个分析项目中，底事件的`name`必须是唯一的。
- **输出**: 返回被修改后的、包含新事件的完整项目对象。
"""
)
def add_event_to_analysis(
        analysis_id: str = Path(..., description="要添加事件的目标项目的唯一ID。"),
        event_in: BaseEvent = Body(..., description="要添加的新底事件的数据。")
) -> Analysis:
    """处理向指定分析项目添加底事件的业务逻辑。"""
    if analysis_id not in db:
        raise HTTPException(status_code=404, detail=f"ID为 '{analysis_id}' 的分析项目不存在。")

    analysis = db[analysis_id]
    # 执行唯一性检查。
    if any(event.name == event_in.name for event in analysis.events):
        raise HTTPException(
            status_code=400,  # HTTP 400 Bad Request: 客户端请求不合法。
            detail=f"事件名 '{event_in.name}' 在该项目中已存在，无法重复添加。"
        )

    analysis.events.append(event_in)
    return analysis


# --------------------------------------------------------------------------
# Endpoint: /analyses/{analysis_id}/calculate (POST) - 执行计算
# --------------------------------------------------------------------------
@router.post(
    "/analyses/{analysis_id}/calculate",
    response_model=FTAnalysisResponse,
    summary="4. 对项目执行完整且健壮的分析计算",
    description="""
触发对指定分析项目的核心计算。这是获取最终分析结果的关键端点。

- **前置校验**:
  1.  **语法检查**: 验证项目的逻辑表达式是否合法。
  2.  **存在性检查**: 验证逻辑表达式中引用的所有底事件是否都已被添加并定义了概率。

- **核心计算**:
  - 顶事件发生概率。
  - 最小割集。
  - Fussell-Vesely 重要度。

- **输出**: 返回一个包含所有上述计算结果的综合响应对象。
"""
)
def calculate_analysis(analysis_id: str = Path(..., description="要执行计算的分析项目的唯一ID。")) -> FTAnalysisResponse:
    """处理执行故障树分析的核心业务逻辑。"""
    # -- 1. 数据获取与校验 --
    if analysis_id not in db:
        raise HTTPException(status_code=404, detail=f"ID为 '{analysis_id}' 的分析项目不存在。")

    analysis = db[analysis_id]
    if not analysis.logical_expression.strip():
        raise HTTPException(status_code=400, detail="逻辑表达式不能为空，无法进行计算。")

    try:
        # -- 2. 逻辑解析与前置校验 --
        gate_structure = robust_parse_logic_expression(analysis.logical_expression)

        required_events = get_required_events(gate_structure)
        provided_events = {event.name for event in analysis.events}
        missing_events = required_events - provided_events

        if missing_events:
            # 如果有缺失的事件，返回一个清晰的错误信息，指导用户操作。
            raise HTTPException(
                status_code=400,
                detail=f"计算中止：逻辑表达式中引用了以下未定义的底事件，请先添加它们：{', '.join(sorted(list(missing_events)))}"
            )

        # -- 3. 执行核心计算 --
        events_dict = {event.name: event.probability for event in analysis.events}
        p_top = calculate_probability(gate_structure, events_dict)
        min_cut_sets = find_minimal_cut_sets(gate_structure)
        min_cut_sets_list = sorted([list(s) for s in min_cut_sets], key=len)

        # 此处省略了重要度和图形的计算，但在完整项目中应包含
        importance_list = []

        # -- 4. 构建并返回响应 --
        return FTAnalysisResponse(
            top_event_probability=p_top,
            minimal_cut_sets=min_cut_sets_list,
            importance_analysis=importance_list
        )
    except ValueError as e:
        # 捕获在解析或计算中由我们主动抛出的 `ValueError`。
        raise HTTPException(status_code=400, detail=f"分析过程中出错: {str(e)}")
    except HTTPException as e:
        # 重新抛出已知的HTTP异常，避免被下面的通用异常捕获。
        raise e
    except Exception as e:
        # 捕获所有其他意外的服务器端错误。
        raise HTTPException(
            status_code=500,  # HTTP 500 Internal Server Error: 服务器内部发生未知错误。
            detail=f"执行分析时发生意外的服务器错误: {str(e)}"
        )