# Settings

import streamlit as st
import os
import ipaddress
from urllib.parse import urlparse
import httpx

# ==========================================
# 辅助函数
# ==========================================
def validate_base_url(base_url: str) -> tuple[bool, str]:
    """仅进行 URL 和 SSRF 基础防护校验。"""
    base_url = base_url.strip().rstrip("/")
    try:
        parsed = urlparse(base_url)
    except Exception:
        return False, st.session_state.lang["settings"]["validate_invalid_url"]
    if parsed.scheme not in ("https", "http"):
        return False, st.session_state.lang["settings"]["validate_invalid_scheme"]
    if not parsed.hostname:
        return False, st.session_state.lang["settings"]["validate_missing_hostname"]
    hostname = parsed.hostname.lower()
    # 生产环境通常建议仅允许 HTTPS。
    blocked_hosts = {"localhost", "0.0.0.0", "metadata.google.internal"}
    if hostname in blocked_hosts or hostname.endswith(".localhost"):
        return False, st.session_state.lang["settings"]["validate_blocked_localhost"]
    # 阻止直接填写的内网/IP 地址。
    try:
        ip = ipaddress.ip_address(hostname)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
        ):
            return False, st.session_state.lang["settings"]["validate_blocked_ip"]
    except ValueError:
        # hostname 是域名，不是 IP。
        # 生产环境还应在服务端做 DNS 解析后二次校验。
        pass
    return True, base_url

def test_openai_compatible_config(
    base_url: str,
    api_key: str,
    model: str,
) -> tuple[bool, str]:
    """测试 OpenAI-compatible 的 API 配置。"""
    ok, result = validate_base_url(base_url)
    if not ok:
        return False, result
    base_url = result
    api_key = api_key.strip()
    model = model.strip()
    if len(api_key) < 10:
        return False, st.session_state.lang["settings"]["test_invalid_api_key"]
    if not model:
        return False, st.session_state.lang["settings"]["test_missing_model"]
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    # 这是发送给模型的测试指令，不作为界面文本翻译。
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
    }
    timeout = httpx.Timeout(
        timeout=15.0,
        connect=5.0,
    )
    try:
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            response = client.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
        if 200 <= response.status_code < 300:
            return True, st.session_state.lang["settings"]["test_success"]
        # 不要把 Key 或完整底层报错直接回显。
        if response.status_code == 401:
            return False, st.session_state.lang["settings"]["test_unauthorized"]
        if response.status_code == 403:
            return False, st.session_state.lang["settings"]["test_forbidden"]
        if response.status_code == 404:
            return False, st.session_state.lang["settings"]["test_not_found"]
        if response.status_code == 429:
            return False, st.session_state.lang["settings"]["test_rate_limited"]
        if 500 <= response.status_code < 600:
            return False, st.session_state.lang["settings"]["test_server_error"]
        return False, st.session_state.lang["settings"]["test_http_error"].format(
            status_code=response.status_code
        )
    except httpx.ConnectTimeout:
        return False, st.session_state.lang["settings"]["test_connect_timeout"]
    except httpx.ReadTimeout:
        return False, st.session_state.lang["settings"]["test_read_timeout"]
    except httpx.ConnectError:
        return False, st.session_state.lang["settings"]["test_connect_error"]
    except httpx.HTTPError:
        return False, st.session_state.lang["settings"]["test_network_error"]

# ==========================================
# Settings 页面
# ==========================================
st.title(st.session_state.lang["settings"]["page_title"])
model_settings, path_settings = st.tabs(
    [
        st.session_state.lang["settings"]["page_model_tab"],
        st.session_state.lang["settings"]["page_path_tab"],
    ]
)
with model_settings:
    st.subheader(st.session_state.lang["settings"]["page_model_heading"])
    st.caption(st.session_state.lang["settings"]["page_model_caption"])
    base_url = st.text_input(
        st.session_state.lang["settings"]["page_base_url_label"],
        value=st.session_state.get("base_url", ""),
        placeholder="https://openrouter.ai/api/v1",
    )
    if base_url:
        try:
            url_valid, url_message = validate_base_url(base_url)
            if not url_valid:
                st.warning(url_message)
        except Exception:
            pass
    api_key = st.text_input(
        st.session_state.lang["settings"]["page_api_key_label"],
        type="password",
        value=st.session_state.get("api_key", ""),
        placeholder=st.session_state.lang["settings"]["page_api_key_placeholder"],
    )
    model = st.text_input(
        st.session_state.lang["settings"]["page_model_label"],
        value=st.session_state.get("model", ""),
        placeholder="deepseek/deepseek-v3.2",
    )
    left_col, _, right_col = st.columns([1, 2, 1])
    with left_col:
        if st.button(
            st.session_state.lang["settings"]["page_test_button"],
            type="secondary",
            use_container_width=True,
        ):
            with st.spinner(st.session_state.lang["settings"]["page_test_spinner"]):
                success, message = test_openai_compatible_config(
                    base_url=base_url,
                    api_key=api_key,
                    model=model,
                )
            if success:
                st.success(message)
                st.session_state.api_key = api_key
                st.session_state.base_url = base_url
                st.session_state.model = model
                st.session_state.model_config = True
            else:
                st.error(message)
    with right_col:
        if st.button(
            st.session_state.lang["settings"]["page_clear_button"],
            type="primary",
            use_container_width=True,
        ):
            st.session_state.api_key = ""
            st.session_state.base_url = ""
            st.session_state.model = ""
            st.session_state.model_config = False
    # 显示当前配置状态。
    if st.session_state.get("model_config"):
        st.info(st.session_state.lang["settings"]["page_model_connected"])
    else:
        st.warning(st.session_state.lang["settings"]["page_model_disconnected"])

    st.markdown("---")
    st.markdown(
        st.session_state.lang["settings"]["page_openrouter_heading"])
    st.caption(
        st.session_state.lang["settings"]["page_openrouter_caption"]
    )
    st.markdown(
        st.session_state.lang["settings"]["page_openrouter_url_heading"])
    st.code(
        "https://openrouter.ai/api/v1",
        language=None,)
    st.markdown(
        st.session_state.lang["settings"]["page_openrouter_key_heading"])
    st.caption(
        st.session_state.lang["settings"]["page_openrouter_demo_key"])
    st.write(
        st.session_state.lang["settings"]["page_openrouter_key_instruction"])
    st.info(
        st.session_state.lang["settings"]["page_openrouter_link"])
    st.markdown(
        st.session_state.lang["settings"]["page_openrouter_models_heading"])
    st.caption(
        st.session_state.lang["settings"]["page_openrouter_models_caption"])
    st.info(
        st.session_state.lang["settings"]["page_openrouter_models_info"])
    st.code(
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        language=None,)
    st.code(
        "baidu/ernie-5.5-flash-preview:free",
        language=None,)
    st.code(
        "nvidia/nemotron-3.5-super-vl:free",
        language=None,)

with path_settings:
    st.subheader(st.session_state.lang["settings"]["page_path_heading"])
    current_path = st.session_state.get("file_path") or ""
    file_path = st.text_input(
        st.session_state.lang["settings"]["page_path_label"],
        value=current_path,
        help=st.session_state.lang["settings"]["page_path_help"],
        placeholder=st.session_state.lang["settings"]["page_path_placeholder"].format(
            path=current_path
        ),
    )
    if os.path.exists(file_path):
        st.session_state.file_path = file_path
    else:
        st.warning(st.session_state.lang["settings"]["page_path_invalid"])

