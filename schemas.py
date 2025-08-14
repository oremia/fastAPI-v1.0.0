# schemas.py
"""
模块: schemas.py
作用: 定义项目中全局共享的Pydantic模型。
      当前仅包含全应用统一的API响应模型。
"""
from pydantic import BaseModel, Field
from typing import TypeVar, Generic, Optional

# 创建一个泛型类型变量，这让 GenericResponse 可以包裹任何类型的数据
T = TypeVar('T')


class GenericResponse(BaseModel, Generic[T]):
    """
    标准API响应模型。
    项目中所有API端点都应直接或间接地使用此结构，以确保前端处理逻辑的统一性。

    Attributes:
        code (int): 业务状态码, 例如 0 表示成功, 其他数字表示各类错误。
        message (str): 给前端的提示信息。
        data (Optional[T]): 泛型数据字段，可以是任何类型，包括None。
    """
    code: int = Field(default=0, description="业务状态码, 0:成功")
    message: str = Field(default="success", description="提示信息")
    data: Optional[T] = Field(default=None, description="响应数据")