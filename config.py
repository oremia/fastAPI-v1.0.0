"""
模块: config.py
作用: 集中管理应用的所有配置项。(简化版)

说明:
在此版本中，我们不再从 .env 文件加载配置，而是直接使用在 Settings 类中
定义的默认值。这使得配置完全由代码控制，简化了部署和调试。
"""
import os
from typing import List
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    """
    应用配置类。
    所有配置项都在此类中以默认值的形式硬编码。
    """
    # --- 项目信息配置 ---
    PROJECT_NAME: str = "综合性安全评估框架 API"
    PROJECT_VERSION: str = "1.0.0"
    DESCRIPTION: str = "一个集成了风险矩阵、FHA和FTA分析工具的FastAPI后端。"

    # --- CORS 跨域配置 ---
    # 此处为硬编码的允许来源列表
    BACKEND_CORS_ORIGINS: List[str] = [
        "http://localhost",
        "http://localhost:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5173",
    ]

    # --- 路由配置 ---
    API_V1_STR: str = "/api"

# 创建一个全局唯一的配置实例，在应用各处导入使用
settings = Settings()