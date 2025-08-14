"""
模块: main.py
作用: FastAPI应用的主入口文件 (Application Factory) - 最终集成版

核心职责:
1. 创建并配置FastAPI应用实例。
2. 加载和设置中间件 (如CORS)。
3. 从各业务模块文件 (`risk_matrix_api.py`, `fha_api.py`, `fta_api.py`) 导入其 APIRouter。
4. 将所有业务路由挂载到主应用上，并统一添加 /api 前缀。
5. 定义全局异常处理器，确保API响应的统一性。
"""
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware

# 导入配置实例和标准响应模型
from config import settings
from schemas import GenericResponse

# ==============================================================================
# 核心集成点：从您提供的最终版文件中导入真实的 APIRouter 实例
# ==============================================================================
from risk_matrix_api import router as risk_matrix_router
from fha_api import router as fha_router
from fta_api import router as fta_router
# ==============================================================================

# --- 1. 应用实例化与元数据配置 ---
app = FastAPI(
    title=settings.PROJECT_NAME,
    description=settings.DESCRIPTION,
    version=settings.PROJECT_VERSION,
    openapi_url=f"{settings.API_V1_STR}/openapi.json",
    docs_url="/docs",
    redoc_url="/redoc"
)

# --- 2. 全局异常处理器 ---
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content=GenericResponse(code=exc.status_code, message=exc.detail, data=None).model_dump(),
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content=GenericResponse(code=422, message="请求参数校验错误", data=exc.errors()).model_dump(),
    )

@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=GenericResponse(code=500, message="服务器内部错误", data=None).model_dump(),
    )

# --- 3. 中间件配置 ---
app.add_middleware(
    CORSMiddleware,
    allow_origins=[str(origin) for origin in settings.BACKEND_CORS_ORIGINS],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- 4. 业务模块路由挂载 ---
# 将导入的三个核心业务模块的路由集成到主应用中。
# 我们在这里为所有模块统一加上 /api 前缀，形成如 /api/risk-matrix/model 的最终路径。
# 每个模块内部定义的 tags 会被保留，用于在API文档中进行专业分组。
app.include_router(risk_matrix_router, prefix=settings.API_V1_STR)
app.include_router(fha_router, prefix=settings.API_V1_STR)
app.include_router(fta_router, prefix=settings.API_V1_STR)

# --- 5. 根路径端点 ---
@app.get("/",
         summary="API 根路径",
         tags=["通用 (General)"],
         response_model=GenericResponse[str],
         include_in_schema=True)
def read_root():
    """
    访问API根路径，返回欢迎信息。主要用于API的健康检查。
    """
    welcome_message = f"欢迎使用 {settings.PROJECT_NAME}, 请访问 /docs 查看API文档。"
    return GenericResponse(data=welcome_message)