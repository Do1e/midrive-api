class LoginError(Exception):
    """小米云服务登录、会话验证或凭据读写失败。"""


class APIError(Exception):
    """云盘或相册操作失败。code 为小米服务返回的业务错误码。"""

    def __init__(self, message: str, code: int | None = None):
        self.code = code
        super().__init__(message if code is None else f"{message}（错误码 {code}）")
