import json
import re
import sys
import time
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import requests
from qrcode import QRCode

from .errors import APIError, LoginError


_CLOUD = "https://i.mi.com"
_ACCOUNT = "https://account.xiaomi.com"
_QR_EXPIRED = "二维码已过期，请重新登录。"
_ACCOUNT_HEADERS = {
    "Origin": _ACCOUNT,
    "Referer": f"{_ACCOUNT}/",
    "X-Requested-With": "XMLHttpRequest",
}


@dataclass(frozen=True, repr=False)
class QRLogin:
    """一次扫码请求。仅向用户展示 qr_url 或将 login_url 编码为二维码。"""

    qr_url: str
    login_url: str
    timeout: int
    _poll_url: str
    _device_id: str
    _issued_at: float = field(default_factory=time.monotonic, init=False)


def _get(url: str, *, timeout: int = 20, **kwargs) -> requests.Response:
    try:
        return requests.get(url, timeout=(10, timeout), allow_redirects=False, **kwargs)
    except requests.Timeout:
        raise LoginError("连接小米服务超时，请重试。") from None
    except requests.RequestException:
        # 请求异常可能包含完整的扫码或回调地址。
        raise LoginError("无法连接小米服务，请检查网络。") from None


def _json(response: requests.Response) -> dict:
    if response.status_code != 200:
        raise LoginError(f"小米服务返回 HTTP {response.status_code}。")
    try:
        data = json.loads(response.text.strip().removeprefix("&&&START&&&"))
    except ValueError:
        raise LoginError("小米服务未返回有效的 JSON。") from None
    if not isinstance(data, dict):
        raise LoginError("小米服务返回的数据格式异常。")
    return data


def _check_result(data: dict) -> None:
    code = data.get("code")
    if code == 70031:
        raise LoginError(_QR_EXPIRED)
    if data.get("securityStatus", 0) != 0 or data.get("notificationUrl"):
        raise LoginError("请先在小米账号中完成安全验证，再重新登录。")
    if type(code) is not int:
        raise LoginError("小米服务未返回有效的状态码。")
    if code != 0:
        raise LoginError(f"小米服务返回错误码 {code}。")


def _cookie(value: object) -> str:
    if not isinstance(value, str) or ";" in value or not re.fullmatch(r"[!-~]+", value):
        raise LoginError("登录凭据缺失或格式异常。")
    return value


def _account_url(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"https://(?:[a-z0-9-]+\.)*account\.xiaomi\.com/[^\s\\]+", value
    ):
        raise LoginError("小米账号返回的扫码地址无效。")
    return value


def _device_cookies(device_id: str) -> dict:
    return {"deviceId": device_id, "pass_ua": "web", "uLocale": "zh_CN"}


def _poll(qr: QRLogin) -> requests.Response:
    deadline = qr._issued_at + qr.timeout
    # 长连接可能在二维码过期前断开。重连一次，沿用原来的截止时间。
    for attempt in range(2):
        remaining = ceil(deadline - time.monotonic())
        if remaining <= 0:
            break
        try:
            return _get(
                qr._poll_url,
                cookies=_device_cookies(qr._device_id),
                headers=_ACCOUNT_HEADERS,
                timeout=remaining,
            )
        except LoginError:
            if attempt and time.monotonic() < deadline:
                raise
    raise LoginError(_QR_EXPIRED)


def _service_login(cookies: dict) -> dict:
    boot = _json(
        _get(f"{_CLOUD}/api/user/login", params={"followUp": f"{_CLOUD}/", "_locale": "zh_CN"})
    )
    _check_result(boot)
    data = boot.get("data")
    url = data.get("loginUrl") if isinstance(data, dict) else None
    if not isinstance(url, str) or not url.startswith(f"{_ACCOUNT}/pass/serviceLogin?"):
        raise LoginError("小米云服务返回的登录地址无效。")
    return _json(_get(url, params={"_json": "true"}, cookies=cookies))


def _check_session(auth: dict) -> bool:
    response = _get(
        f"{_CLOUD}/status/lite/setting",
        params={"type": "AutoRenewal", "inactiveTime": "10"},
        cookies={"userId": auth["userId"], "serviceToken": auth["serviceToken"]},
    )
    if response.status_code == 401:
        return False
    data = _json(response)
    if data.get("R") == 401 or data.get("code") == 401:
        return False
    _check_result(data)
    if response.cookies.get("serviceToken"):
        auth["serviceToken"] = _cookie(response.cookies["serviceToken"])
    return True


class CloudSession:
    """小米云服务登录、会话续期和已认证的请求。"""

    _command: str
    _service: str
    _errors: dict[int, str]

    def __init__(self, auth_data_path: str | Path | None = None):
        if auth_data_path is None:
            auth_data_path = Path.home() / ".config" / "midrive" / "auth.json"
        path = Path(auth_data_path).expanduser()
        self.auth_data_path = path / "auth.json" if path.is_dir() else path

    def _save(self, auth: dict) -> None:
        path = self.auth_data_path
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with TemporaryDirectory(dir=path.parent) as directory:
                temp = Path(directory) / "auth.json"
                temp.write_text(json.dumps(auth, indent=2), encoding="utf-8")
                temp.chmod(0o600)
                temp.replace(path)
        except OSError:
            raise LoginError("无法保存认证文件，请检查目录和写入权限。") from None

    def _finish_login(self, result: dict, auth: dict) -> None:
        if result.get("securityStatus") != 0:
            raise LoginError("小米账号未确认登录安全状态。")
        if str(result.get("userId", auth["userId"])) != auth["userId"]:
            raise LoginError("续期返回的账号与原账号不一致。")
        location = result.get("location")
        if not isinstance(location, str) or not location.startswith(f"{_CLOUD}/sts?"):
            raise LoginError("小米账号返回的云服务回调地址无效。")
        response = _get(location, headers={"Referer": f"{_ACCOUNT}/"})
        if response.status_code not in (200, 302):
            raise LoginError(f"小米云服务登录回调失败，HTTP {response.status_code}。")
        if response.cookies.get("userId", auth["userId"]) != auth["userId"]:
            raise LoginError("小米云服务返回的账号与登录账号不一致。")
        auth["serviceToken"] = _cookie(response.cookies.get("serviceToken"))
        if not _check_session(auth):
            raise LoginError("小米云服务未接受新会话，请重新登录。")
        self._save(auth)

    def _load(self) -> dict | None:
        try:
            auth = json.loads(self.auth_data_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise LoginError("无法读取认证文件，请检查权限和 JSON 格式。") from None
        if not isinstance(auth, dict):
            raise LoginError("认证文件格式异常。")
        for key in ("userId", "deviceId", "passToken", "serviceToken"):
            _cookie(auth.get(key))
        return auth

    @property
    def available(self) -> bool:
        """在线验证本地会话。会话失效时尝试续期，网络异常时抛出 LoginError。"""
        auth = self._load()
        if auth is None:
            return False
        token = auth["serviceToken"]
        if _check_session(auth):
            if auth["serviceToken"] != token:
                self._save(auth)
            return True
        return self._refresh(auth)

    def _refresh(self, auth: dict) -> bool:
        cookies = _device_cookies(auth["deviceId"])
        cookies.update(userId=auth["userId"], passToken=auth["passToken"])
        result = _service_login(cookies)
        if result.get("code") == 70016:
            return False
        _check_result(result)
        if result.get("passToken"):
            auth["passToken"] = _cookie(result["passToken"])
        self._finish_login(result, auth)
        return True

    def _error(self, code: object) -> APIError:
        if type(code) is not int:
            return APIError(f"{self._service}响应缺少有效状态码。")
        return APIError(self._errors.get(code, f"{self._service}操作失败"), code)

    def _request(self, path: str, *, params: dict | None = None, form: dict | None = None) -> dict:
        auth = self._load()
        if not auth:
            raise LoginError(f"未登录，请运行 {self._command} login。")
        for attempt in range(2):
            cookies = {"userId": auth["userId"], "serviceToken": auth["serviceToken"]}
            try:
                response = requests.request(
                    "GET" if form is None else "POST",
                    _CLOUD + path,
                    params=params,
                    data=None if form is None else {**form, "serviceToken": auth["serviceToken"]},
                    cookies=cookies,
                    allow_redirects=False,
                    timeout=(10, 30),
                )
            except requests.RequestException:
                raise APIError(f"{self._service}请求中断，请核实操作结果后重试。") from None

            if response.status_code == 401:
                body = {"code": 401}
            elif response.status_code != 200:
                raise APIError(f"{self._service}请求失败，HTTP {response.status_code}。")
            else:
                try:
                    body = response.json()
                except ValueError:
                    raise APIError(f"{self._service}响应不是有效的 JSON。") from None
            if not isinstance(body, dict):
                raise APIError(f"{self._service}响应格式异常。")
            if body.get("code") != 401 and body.get("R") != 401:
                break
            # 只有明确的未授权响应才重试，避免重复执行写操作。
            if attempt or not self._refresh(auth):
                raise LoginError(f"会话已失效，请运行 {self._command} login。")
        code = body.get("code")
        if type(code) is not int or code != 0:
            raise self._error(code)
        data = body.get("data")
        if data is not None and not isinstance(data, dict):
            raise APIError(f"{self._service}返回的数据格式异常。")
        token = response.cookies.get("serviceToken")
        if token and token != auth["serviceToken"]:
            auth["serviceToken"] = _cookie(token)
            self._save(auth)
        return data or {}

    def start_login(self) -> QRLogin | None:
        """复用有效会话，或返回待确认的扫码请求。已登录时返回 None。"""
        if self.available:
            return None

        device_id = f"wb_{uuid4()}"
        cookies = _device_cookies(device_id)
        boot = _service_login(cookies)
        # 未登录时账号服务用 70016 返回生成二维码所需的参数。
        if boot.get("code") != 70016:
            _check_result(boot)
        fields = ("sid", "qs", "callback", "_sign", "serviceParam")
        if boot.get("sid") != "i.mi.com" or not all(isinstance(boot.get(k), str) for k in fields):
            raise LoginError("缺少小米云服务登录参数。")
        params = {key: boot[key] for key in fields}
        params.update(
            _locale="zh_CN",
            _qrsize="480",
            _dc=int(time.time() * 1000),
            needTheme="false",
            showActiveX="false",
            bizDeviceType="",
        )
        data = _json(
            _get(
                f"{_ACCOUNT}/longPolling/loginUrl",
                params=params,
                cookies=cookies,
                headers=_ACCOUNT_HEADERS,
            )
        )
        _check_result(data)
        timeout = data.get("timeout")
        if type(timeout) is not int or not 0 < timeout <= 600:
            raise LoginError("二维码有效期异常。")
        return QRLogin(
            qr_url=_account_url(data.get("qr")),
            login_url=_account_url(data.get("loginUrl")),
            timeout=timeout,
            _poll_url=_account_url(data.get("lp")),
            _device_id=device_id,
        )

    def wait_for_login(self, qr: QRLogin) -> None:
        """等待手机确认。小米云服务验证成功后保存凭据。"""
        response = _poll(qr)
        result = _json(response)
        _check_result(result)
        user_id = result.get("userId") or response.cookies.get("userId")
        if not str(user_id).isascii() or not str(user_id).isdigit():
            raise LoginError("小米账号未返回有效的用户 ID。")
        auth = {
            "deviceId": qr._device_id,
            "userId": str(user_id),
            "passToken": _cookie(result.get("passToken") or response.cookies.get("passToken")),
        }
        self._finish_login(result, auth)

    def login(self) -> None:
        """优先复用会话，需要时在终端显示二维码并等待手机确认。"""
        qr = self.start_login()
        if qr is None:
            return
        print(f"请在 {qr.timeout} 秒内用手机「设置 → 小米账号」扫码并确认登录。")
        code = QRCode()
        code.add_data(qr.login_url)
        code.print_ascii(tty=sys.stdout.isatty(), invert=True)
        print(f"也可打开二维码图片：{qr.qr_url}", flush=True)
        self.wait_for_login(qr)
