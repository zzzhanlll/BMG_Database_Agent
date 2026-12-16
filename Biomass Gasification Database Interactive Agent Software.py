import random
from datetime import datetime
import os
import json
import logging
import pandas as pd
from typing import List, Dict, Any, Generator
from langchain_openai import ChatOpenAI
from langchain_neo4j import Neo4jGraph
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.runnables.history import RunnableWithMessageHistory
from langchain_community.chat_message_histories import FileChatMessageHistory
from langchain_core.messages import ChatMessage
from operator import itemgetter
import re
import streamlit as st
from neo4j_viz import Node, Relationship, VisualizationGraph
import streamlit.components.v1 as components
import html
from BMGPrompt import (
    CYPHER_SYSTEM_PROMPT,
    OUTPUT_PROMPT,
    ANSWER_SYSTEM_PROMPT,
    PROPERTIES_DESCRIPTION,
    FEWSHOT_EXAMPLES)
from Support_function import HistoryManager
from openai import BadRequestError
from io import BytesIO
import numpy as np
import matplotlib.pyplot as plt
import seaborn as sns

# =================================================================================================== #
### 辅助函数 ###
# =================================================================================================== #
@st.cache_data
def load_translations(lang):
    with open(f"locales/{lang}.json", "r", encoding="utf-8") as f:
        return json.load(f)

if "load_lang" not in st.session_state:
    st.session_state.load_lang = "en"

if "lang" not in st.session_state:
    st.session_state.lang = None

st.session_state.lang = load_translations(st.session_state.load_lang)
agent = st.session_state.lang["agent"]
@st.cache_resource
def get_history_manager(chat_history_dir):
    """获取历史管理器单例"""
    return HistoryManager(chat_history_dir)

def create_logger(loaded_conversation_id: str) -> logging.Logger:
    # 清除之前的日志处理器
    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        handler.close()
        root_logger.removeHandler(handler)

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(message)s',
        handlers=[
            logging.FileHandler(
                os.path.join(f"{st.session_state.file_path}/records/log", f"{loaded_conversation_id}.txt"),
                mode='a',
                encoding='utf-8'
            ),
        ],
        force=True
    )
    return logging.getLogger()

def sanitize_markdown(content):
    """
    安全渲染Markdown内容
    """
    if content is None:
        return ""

    content = str(content)

    # 处理代码块
    code_pattern = r'(```(?:cypher|sql|python|json|)?\s*[\s\S]*?```|~~~\s*[\s\S]*?~~~)'
    parts = re.split(code_pattern, content)

    result_parts = []
    for i, part in enumerate(parts):
        is_code_block = i % 2 == 1
        if is_code_block:
            result_parts.append(part)
        else:
            # 检查是否是Cypher查询
            if re.search(r'^\s*(MATCH|RETURN|WHERE|CREATE|DELETE|MERGE)\b', part, re.IGNORECASE | re.MULTILINE):
                wrapped_part = f"```cypher\n{part.strip()}\n```"
                result_parts.append(wrapped_part)
            else:
                # 清理非代码内容
                cleaned = re.sub(r'^:::.+', '', part, flags=re.MULTILINE)
                cleaned = cleaned.replace(':::', '')
                cleaned = re.sub(r'\{#.*?\}', '', cleaned)

                # 只转义HTML标签（防止XSS），保留Markdown语法
                import html
                cleaned = html.escape(cleaned)

                result_parts.append(cleaned)

    return ''.join(result_parts)

def render_content(content, placeholder=None):
    try:
        sanitized = sanitize_markdown(content)
        if placeholder:
            placeholder.markdown(sanitized)
        else:
            st.markdown(sanitized)
    except Exception as e:
        st.error(
            st.session_state.lang["agent"]["markdown_render_error"].format(
                error=e
            )
        )
        if placeholder:
            placeholder.text(content)
        else:
            st.text(content)

def safe_chat(role_type, content):
    with st.chat_message(role_type):
        render_content(content, st.empty())

# ========== 对话预览对话框 ==========
@st.dialog(st.session_state.lang["agent"]["preview_dialog_title"])
def show_conversation_preview(conversation: Dict[str, Any]):
    """显示对话预览"""
    agent = st.session_state.lang["agent"]
    st.markdown(
        agent["preview_title"].format(title=conversation["title"])
    )
    st.markdown(
        agent["preview_id"].format(id=conversation["id"])
    )
    st.markdown(
        agent["preview_time"].format(time=conversation["timestamp"])
    )
    st.markdown(
        agent["preview_message_count"].format(
            count=conversation["message_count"]
        )
    )
    st.markdown("---")
    st.markdown(agent["preview_heading"])
    preview_count = min(5, len(conversation.get("messages", [])))
    for i, msg in enumerate(conversation.get("messages", [])[:preview_count]):
        msg_type = msg.get("type", "")
        data = msg.get("data", {})
        content = data.get("content", "")
        if msg_type == "human" or data.get("type") == "human":
            st.markdown(
                agent["preview_user"].format(content=content[:100])
            )
        else:
            if isinstance(content, str) and content.strip().startswith("{"):
                try:
                    content_dict = json.loads(content)
                    thought = content_dict.get("thought_process", "")
                    if thought:
                        st.markdown(
                            agent["preview_assistant"].format(
                                content=thought[:100]
                            )
                        )
                    else:
                        st.markdown(
                            agent["preview_assistant"].format(
                                content=content[:100]
                            )
                        )
                except Exception:
                    st.markdown(
                        agent["preview_assistant"].format(
                            content=content[:100]
                        )
                    )
            else:
                st.markdown(
                    agent["preview_assistant"].format(
                        content=content[:100]
                    )
                )
    if len(conversation.get("messages", [])) > preview_count:
        st.info(
            agent["preview_remaining"].format(
                count=len(conversation["messages"]) - preview_count
            )
        )

def clean_bmg_data(df, selected_columns):
    """
    清洗BMG数据
    """
    # 只保留选中列
    cleaned_df = df[selected_columns].copy()
    cleaned_df = cleaned_df.dropna()

    if cleaned_df.empty:
        return cleaned_df

    # 定义列组
    cho_group = ['C', 'H', 'O']
    afv_group = ['ash', 'fc', 'volatile']
    hccc_group = ['H2', 'CO', 'CO2', 'CH4']

    if 'T' in selected_columns:
        cleaned_df['T'] = cleaned_df['T'].apply(convert_temp)

    # 首先对所有选中的列应用extract_numeric，确保它们是数值类型
    for col in selected_columns:
        cleaned_df[col] = cleaned_df[col].apply(extract_numeric)

    # 再次删除NaN（转换后可能产生新的NaN）
    cleaned_df = cleaned_df.dropna()

    if cleaned_df.empty:
        return cleaned_df

    # 比例归一化处理
    for group in [cho_group, afv_group, hccc_group]:
        if all(col in selected_columns for col in group):
            group_df = cleaned_df[group].dropna()
            if not group_df.empty:
                group_sum = group_df.sum(axis=1).replace(0, np.nan)
                for col in group:
                    cleaned_df.loc[group_df.index, col] = group_df[col] / group_sum

    # 对 ER、T 和 Agent_biomass_ratio 进行列归一化
    for col in ['ER', 'T', 'Agent_biomass_ratio']:
        if col in selected_columns and col in cleaned_df.columns:
            cleaned_df[col] = normalize_column(cleaned_df[col])

    return cleaned_df.dropna()

def standardize_bmg_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    将查询结果中的数据库属性名转换为主应用清洗函数使用的列名。
    仅转换明确列出的名称；
    不修改原始 DataFrame。
    """
    column_aliases = {
        # 元素分析
        "C(wt_%)": "C",
        "H(wt_%)": "H",
        "O(wt_%)": "O",
        # 工业分析
        "Ash(wt_%)": "ash",
        "Fixed_carbon(wt_%)": "fc",
        "Volatile_matter(wt_%)": "volatile",
        # 反应器参数
        "Temperature(K)": "T",
        "Equivalence_ratio": "ER",
        "Agent_to_biomass_ratio": "Agent_biomass_ratio",
    }
    result = df.copy()
    # 相同列名会使后续 df[col] 返回 DataFrame，而不是 Series
    if result.columns.duplicated().any():
        duplicate_names = result.columns[
            result.columns.duplicated()
        ].tolist()
        raise ValueError(
            st.session_state.lang["agent"]["duplicate_columns_error"].format(
                columns=duplicate_names
            )
        )
    rename_map = {}
    for source_name, target_name in column_aliases.items():
        if source_name not in result.columns:
            continue
        # 防止同时有 C 和 C(wt_%) 时转换出两个 C 列
        if target_name in result.columns:
            raise ValueError(
                st.session_state.lang["agent"]["conflicting_columns_error"].format(
                    source=source_name,
                    target=target_name,
                )
            )
        rename_map[source_name] = target_name
    return result.rename(columns=rename_map)

def normalize_column(series):
    """对单列进行 min-max 归一化，常数列设为 0。"""
    series = pd.to_numeric(series, errors="coerce")
    valid_series = series.dropna()
    if valid_series.empty:
        return series
    min_val = valid_series.min()
    max_val = valid_series.max()
    # 常数列：非空值设为 0，空值仍保留 NaN
    if max_val == min_val:
        return series.where(series.isna(), 0.0)
    return (series - min_val) / (max_val - min_val)

def convert_temp(temp, default_unit="K"):
    try:
        value = extract_numeric(temp)
        if pd.isna(value):
            return np.nan
        temp_str = str(temp).upper().strip()
        if "K" in temp_str:
            return value
        if "C" in temp_str:
            return value + 273.15
        # 无单位时按约定处理
        if default_unit == "C":
            return value + 273.15
        if default_unit == "K":
            return value
        return np.nan
    except Exception:
        return np.nan

def extract_numeric(x):
    """提取数值（独立函数，供其他函数调用）"""
    if pd.isna(x):
        return np.nan
    if isinstance(x, (int, float, np.number)):
        return np.nan if pd.isna(x) else float(x)

    x_str = str(x).strip()
    numbers = re.findall(r'[-+]?\d*\.?\d+', x_str)
    return float(numbers[0]) if numbers else np.nan

def generate_visualizations(cleaned_df, output_dir=None):
    """
    生成小提琴图和相关系数热图。

    返回：
        (violin_figure, heatmap_figure)
    """
    agent = st.session_state.lang["agent"]

    if cleaned_df is None or cleaned_df.empty:
        st.warning(agent["plot_no_data"])
        return None, None

    numeric_df = cleaned_df.select_dtypes(include=[np.number]).copy()

    if numeric_df.empty:
        st.warning(agent["plot_no_numeric_columns"])
        return None, None

    fig1 = None
    fig2 = None

    # --------------------------------------------------
    # 1. 小提琴图
    # --------------------------------------------------
    violin_columns = []
    skipped_columns = []

    for col in numeric_df.columns:
        values = numeric_df[col].dropna()

        if len(values) >= 2 and values.nunique() >= 2:
            violin_columns.append(col)
        else:
            skipped_columns.append(col)

    if violin_columns:
        try:
            fig1, ax1 = plt.subplots(figsize=(12, 6))

            violin_data = [
                numeric_df[col].dropna().to_numpy()
                for col in violin_columns
            ]

            ax1.violinplot(
                violin_data,
                showmeans=True,
                showmedians=True,
            )

            ax1.set_xticks(range(1, len(violin_columns) + 1))
            ax1.set_xticklabels(
                violin_columns,
                rotation=45,
                ha="right",
            )
            ax1.set_title(agent["violin_plot_title"])
            ax1.set_ylabel(agent["plot_value_axis"])

            fig1.tight_layout()

        except (ValueError, np.linalg.LinAlgError) as e:
            if fig1 is not None:
                plt.close(fig1)

            fig1 = None
            st.warning(
                agent["violin_plot_failed"].format(error=e)
            )
    else:
        st.info(agent["violin_not_enough_variation"])

    if skipped_columns:
        st.caption(
            agent["violin_skipped_columns"].format(
                columns=", ".join(skipped_columns)
            )
        )

    # --------------------------------------------------
    # 2. 相关系数热图
    # --------------------------------------------------
    if len(numeric_df) >= 2 and len(numeric_df.columns) >= 2:
        correlation_matrix = numeric_df.corr()

        if not correlation_matrix.isna().all().all():
            fig2, ax2 = plt.subplots(figsize=(10, 8))

            sns.heatmap(
                correlation_matrix,
                annot=True,
                fmt=".2f",
                cmap="coolwarm",
                center=0,
                vmin=-1,
                vmax=1,
                mask=correlation_matrix.isna(),
                ax=ax2,
            )

            ax2.set_title(agent["heatmap_title"])
            fig2.tight_layout()
        else:
            st.info(agent["heatmap_not_enough_data"])
    else:
        st.info(agent["heatmap_minimum_requirements"])

    return fig1, fig2

@st.dialog(st.session_state.lang["agent"]["visualization_dialog_title"])
def show_visualization_dialog(
    cleaned_data,
    excel_path=None,
    conversation_id=None,
    idx=None,
):
    """显示数据可视化图表对话框"""
    agent = st.session_state.lang["agent"]

    st.markdown(
        """
        <style>
        /* 白色按钮样式 */
        .stButton button, .stDownloadButton button {
            width: 100%;
            background-color: white;
            color: #333333;
            border: 1px solid #cccccc;
            border-radius: 5px;
            padding: 0.5rem 1rem;
            font-size: 1rem;
        }
        .stButton button:hover, .stDownloadButton button:hover {
            background-color: #f0f0f0;
            border-color: #999999;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    if cleaned_data.empty:
        st.error(agent["visualization_no_data"])
        return

    with st.spinner(agent["visualization_loading"]):
        fig1, fig2 = generate_visualizations(cleaned_data)

    if fig1:
        st.markdown(agent["violin_heading"])
        st.pyplot(fig1)

        col1, col2 = st.columns(2)

        with col1:
            if excel_path and conversation_id and idx is not None:
                if st.button(agent["save_violin"], type="secondary"):
                    save_path = (
                        f"{excel_path}/{conversation_id}_{idx}_violin.png"
                    )
                    fig1.savefig(save_path, dpi=300, bbox_inches="tight")
                    st.success(
                        agent["violin_saved"].format(path=save_path)
                    )

        buf1 = BytesIO()
        fig1.savefig(buf1, format="png", dpi=300, bbox_inches="tight")
        buf1.seek(0)

        with col2:
            st.download_button(
                label=agent["download_violin"],
                data=buf1,
                file_name=f"{conversation_id}_{idx}_violin.png",
                mime="image/png",
            )

    if fig2:
        st.markdown(agent["heatmap_heading"])
        st.pyplot(fig2)

        col1, col2 = st.columns(2)

        with col1:
            if excel_path and conversation_id and idx is not None:
                if st.button(agent["save_heatmap"], type="secondary"):
                    save_path = (
                        f"{excel_path}/{conversation_id}_{idx}_heatmap.png"
                    )
                    fig2.savefig(save_path, dpi=300, bbox_inches="tight")
                    st.success(
                        agent["heatmap_saved"].format(path=save_path)
                    )

        buf2 = BytesIO()
        fig2.savefig(buf2, format="png", dpi=300, bbox_inches="tight")
        buf2.seek(0)

        with col2:
            st.download_button(
                label=agent["download_heatmap"],
                data=buf2,
                file_name=f"{conversation_id}_{idx}_heatmap.png",
                mime="image/png",
            )

@st.dialog(st.session_state.lang["agent"]["cleaning_dialog_title"])
def show_data_cleaning_dialog(raw_data, conversation_id, idx):
    """显示数据清洗和分析对话框。"""
    agent = st.session_state.lang["agent"]
    try:
        raw_data = standardize_bmg_columns(raw_data)
    except ValueError as e:
        st.error(
            agent["cleaning_column_error"].format(error=e)
        )
        return
    st.markdown("---")
    st.title(agent["cleaning_rules_title"])
    st.markdown(agent["cleaning_rules_content"])
    st.markdown("---")
    interest_columns = [
        "C", "H", "O",
        "ash", "fc", "volatile",
        "T", "ER", "Agent_biomass_ratio",
        "H2", "CO", "CO2", "CH4",
    ]
    available_columns = [
        col for col in interest_columns
        if col in raw_data.columns
    ]
    # 检查各组是否完整。
    cho_avail = all(
        col in available_columns
        for col in ["C", "H", "O"]
    )
    afv_avail = all(
        col in available_columns
        for col in ["ash", "fc", "volatile"]
    )
    hccc_avail = all(
        col in available_columns
        for col in ["H2", "CO", "CO2", "CH4"]
    )
    st.markdown(agent["select_analysis_columns"])
    if cho_avail:
        c_selected = st.checkbox(
            agent["cho_group"],
            value=True,
        )
    else:
        c_selected = False
        st.warning(agent["cho_group_incomplete"])
    if afv_avail:
        a_selected = st.checkbox(
            agent["afv_group"],
            value=True,
        )
    else:
        a_selected = False
        st.warning(agent["afv_group_incomplete"])
    if hccc_avail:
        h_selected = st.checkbox(
            agent["gas_group"],
            value=True,
        )
    else:
        h_selected = False
        st.warning(agent["gas_group_incomplete"])
    # 参数列保持原始列名，避免与数据字段不一致。
    other_cols = ["T", "ER", "Agent_biomass_ratio"]
    other_selected = {}
    for col in other_cols:
        if col in available_columns:
            other_selected[col] = st.checkbox(
                col,
                value=True,
            )
    selected = []
    if c_selected and cho_avail:
        selected.extend(["C", "H", "O"])
    if a_selected and afv_avail:
        selected.extend(["ash", "fc", "volatile"])
    if h_selected and hccc_avail:
        selected.extend(["H2", "CO", "CO2", "CH4"])
    for col in other_cols:
        if col in available_columns and other_selected.get(col, False):
            selected.append(col)
    if not selected:
        st.error(agent["no_analysis_columns"])
        return
    if st.button(agent["start_cleaning"], type="primary"):
        with st.spinner(agent["cleaning_loading"]):
            cleaned_data = clean_bmg_data(raw_data, selected)
            if cleaned_data.empty:
                st.error(agent["cleaning_empty"])
                return
            st.success(
                agent["cleaning_complete"].format(
                    count=len(cleaned_data)
                )
            )
            normalized_cols = [
                col
                for col in ["ER", "T", "Agent_biomass_ratio"]
                if col in selected
            ]
            if normalized_cols:
                st.info(
                    agent["normalized_columns"].format(
                        columns=", ".join(normalized_cols)
                    )
                )
                for col in normalized_cols:
                    if col in cleaned_data.columns:
                        st.write(
                            agent["normalized_statistics"].format(
                                column=col,
                                minimum=cleaned_data[col].min(),
                                maximum=cleaned_data[col].max(),
                                mean=cleaned_data[col].mean(),
                            )
                        )
            st.markdown(agent["cleaned_data_heading"])
            st.dataframe(cleaned_data, use_container_width=True)
            excel_path = os.path.join(
                st.session_state.file_path,
                "records/graph",
            )
            param = {
                "data": cleaned_data,
                "excel_path": excel_path,
                "conversation_id": conversation_id,
                "idx": idx,
            }
            keep_idx = f"{st.session_state.loaded_conversation_id}_{idx}"
            st.session_state.viz_cleaned_data_params[keep_idx] = param
            st.info(agent["cleaning_return_hint"])
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        if st.button(
            agent["back"],
            type="primary",
            use_container_width=True,
        ):
            st.rerun()


# =================================================================================================== #
### 连接对话###
# =================================================================================================== #

def get_api_config():
    return {"api_key": st.session_state.api_key,
        "base_url": st.session_state.base_url,
        "model": st.session_state.model,
        "temperature": 0,
        }

def get_new_session_id():
    current_time = datetime.now().strftime("%Y%m%d%H%M%S")
    random_number = random.randint(1000, 9999)
    st.session_state.session_id = f"session_{current_time}_{random_number}"

def init_llms():
    llm_kwargs = get_api_config()
    st.session_state.llm_kwargs = llm_kwargs
    st.session_state.cypher_llm = ChatOpenAI(**llm_kwargs)
    st.session_state.answer_llm = ChatOpenAI(**llm_kwargs)

def conversation_history(session_id):
    if "chat_histories" not in st.session_state:
        st.session_state.chat_histories = {}
    if session_id not in st.session_state.chat_histories:
        st.session_state.chat_histories[session_id] = FileChatMessageHistory(
            f"{st.session_state.file_path}/records/chat_history/{session_id}.json"
        )
    return st.session_state.chat_histories[session_id]

def build_chains():
    """构建并保存 LangChain 对话链"""
    # Cypher 查询链
    cypher_agent_prompt = ChatPromptTemplate.from_messages([
        ("system", CYPHER_SYSTEM_PROMPT),
        ("system", FEWSHOT_EXAMPLES),
        ("system", OUTPUT_PROMPT),
        MessagesPlaceholder(variable_name="chat_history"),
        ("system", st.session_state.neo4j_graph.schema),
        ("system", PROPERTIES_DESCRIPTION),
        ("human", "{question}"),
    ])
    cypher_chain = (
        {
            "question": itemgetter("question"),
            "chat_history": itemgetter("chat_history"),
        }
        | cypher_agent_prompt
        | st.session_state.cypher_llm
    )

    st.session_state.cypher_conversation = RunnableWithMessageHistory(
        cypher_chain,
        conversation_history,
        input_messages_key="question",
        history_messages_key="chat_history",
    )
    # 答案生成链
    answer_agent_prompt = ChatPromptTemplate.from_messages([
        ("system", ANSWER_SYSTEM_PROMPT),
        MessagesPlaceholder(variable_name="chat_history"),
        ("system", st.session_state.neo4j_graph.schema),
        ("human", "{question}"),
    ])
    answer_chain = (
        {
            "chat_history": itemgetter("chat_history"),
            "question": itemgetter("question"),
        }
        | answer_agent_prompt
        | st.session_state.answer_llm
    )

    st.session_state.answer_conversation = RunnableWithMessageHistory(
        answer_chain,
        conversation_history,
        input_messages_key="question",
        history_messages_key="chat_history",
    )

def invoke_conversation(conversation_name, inputs, config=None, **kwargs):
    """调用对话链；temperature 不支持时重建并重试一次"""
    allowed_names = ("cypher_conversation", "answer_conversation")
    if conversation_name not in allowed_names:
        raise ValueError(
            st.session_state.lang["agent"]["unknown_chain_error"].format(
                name=conversation_name
            )
        )
    conversation = st.session_state[conversation_name]
    try:
        return conversation.invoke(inputs, config=config, **kwargs)
    except BadRequestError as exc:
        error_message = str(exc).lower()
        temperature_error = (
            "temperature" in error_message
            and any(
                keyword in error_message
                for keyword in ("unsupported", "not support", "invalid", "only")
            )
        )
        llm_kwargs = st.session_state.llm_kwargs
        # 不是 temperature 错误，或已经移除过该参数
        if not temperature_error or "temperature" not in llm_kwargs:
            raise
        # 移除 temperature，重新创建模型
        new_kwargs = dict(llm_kwargs)
        new_kwargs.pop("temperature")
        st.session_state.llm_kwargs = new_kwargs
        st.session_state.cypher_llm = ChatOpenAI(**new_kwargs)
        st.session_state.answer_llm = ChatOpenAI(**new_kwargs)
        # 旧链仍引用旧模型，因此必须重建
        build_chains()
        # 获取重建后的链，重试一次
        conversation = st.session_state[conversation_name]
        return conversation.invoke(inputs, config=config, **kwargs)

def create_new_conversation():
    """处理新建对话"""
    if not (
        st.session_state.model_config
        and st.session_state.neo4j_status
    ):
        st.error(st.session_state.lang["agent"]["connection_failed"])
        return
    # 保存原状态，失败时恢复
    old_session_id = st.session_state.session_id
    old_loaded_id = st.session_state.loaded_conversation_id
    old_messages = st.session_state.messages
    old_logger = st.session_state.logger
    old_history = st.session_state.get("history")
    try:
        get_new_session_id()
        new_id = st.session_state.session_id
        init_llms()
        build_chains()
        new_logger = create_logger(new_id)
        new_history = conversation_history(new_id)
        st.session_state.messages = []
        st.session_state.loaded_conversation_id = new_id
        st.session_state.logger = new_logger
        st.session_state.history = new_history
    except Exception as e:
        st.session_state.session_id = old_session_id
        st.session_state.loaded_conversation_id = old_loaded_id
        st.session_state.messages = old_messages
        st.session_state.logger = old_logger
        if old_history is not None:
            st.session_state.history = old_history
        else:
            st.session_state.pop("history", None)
        st.error(
            st.session_state.lang["agent"]["agent_connection_failed"].format(
                error=e
            )
        )
        return
    st.rerun()

def load_conversation(conversation_id: str, history_manager: HistoryManager):
    """
    加载历史对话

    Args:
        conversation_id: 对话ID
        history_manager: 历史管理器
    """
    # 加载LangChain格式的消息
    json_exists, langchain_messages = history_manager.load_conversation(conversation_id)

    if json_exists:
        try:
            init_llms()
            build_chains()

            # 更新session state
            st.session_state.messages = langchain_messages
            st.session_state.session_id = conversation_id
            st.session_state.loaded_conversation_id = conversation_id
            st.session_state.logger = create_logger(st.session_state.loaded_conversation_id)
            st.session_state.history = conversation_history(st.session_state.loaded_conversation_id)
            # st.session_state.conversation_modified = False

            st.rerun()
        except Exception as e:
            st.error(
                st.session_state.lang["agent"]["agent_connection_failed"].format(
                    error=e
                )
            )
    else:
        st.error(
            st.session_state.lang["agent"]["load_conversation_failed"].format(
                id=conversation_id
            )
        )
# =================================================================================================== #
### 会话响应 ###
# =================================================================================================== #

def convert_query_result(result, result_type="json", for_display=False):
    """
    转换查询结果

    Args:
        result: 查询结果
        result_type: 返回类型，"json", "df"或"md"
        for_display: 是否用于 Streamlit 显示（默认为 False）
    """
    if result_type == "json":
        return result
    elif result_type == "df":
        df = pd.json_normalize(result)

        if for_display:
            def display_safe_value(x):
                # 先处理复杂结构，避免 pd.isna 返回数组
                if isinstance(x, (list, dict, tuple, set, bytes, np.ndarray)):
                    return str(x)
                # 此时再判断标量空值
                try:
                    if pd.isna(x):
                        return None
                except (TypeError, ValueError):
                    return str(x)
                return x

            for col in df.columns:
                if df[col].dtype == "object":
                    df[col] = df[col].map(display_safe_value)
                    non_null = df[col].dropna()
                    # 混合字符串和数字时统一转成字符串，避免 Arrow 类型冲突
                    value_types = {
                        "str" if isinstance(x, str)
                        else "numeric" if isinstance(x, (int, float, bool, np.number))
                        else "other"
                        for x in non_null
                    }
                    if "other" in value_types or len(value_types) > 1:
                        df[col] = df[col].map(
                            lambda x: None if x is None else str(x)
                        )
        else:
            # 用于保存或其他用途：保持原始类型
            # 只进行必要的安全转换
            def safe_convert(x):
                if x is None:
                    return None
                elif isinstance(x, bytes):
                    return str(x)  # bytes 必须转换
                elif isinstance(x, (list, dict)):
                    return str(x)  # 复杂结构转换为字符串
                else:
                    return x

            df = df.map(safe_convert)

        return df
    elif result_type == "md":
        df = convert_query_result(result, result_type="df")
        return df.to_markdown(index=False)

def summarize_dataframe(result: pd.DataFrame) -> str:
    """
    总结DataFrame结果

    Args:
        result: DataFrame结果
    """
    if isinstance(result, pd.DataFrame):
        summary = f"Size: {result.shape}\n"
        summary += f"Columns: {result.columns.tolist()}\n"
        summary += f"Data types: {result.dtypes.to_dict()}\n"
        sample_size = min(20, len(result))
        summary += f"Sample rows: {result.sample(sample_size).to_markdown() if sample_size > 0 else 'No rows available'}\n"
        return summary
    else:
        return str(result)[:20000]

def get_data(cypher_query, for_display=False) -> pd.DataFrame:
    """
    获取数据

    Args:
        cypher_query: Cypher 查询语句
        for_display: 是否用于 Streamlit 显示

    """
    data = st.session_state.neo4j_graph.query(cypher_query)
    convert_data = convert_query_result(data, result_type="df", for_display=for_display)
    return convert_data

def task_execution(question: str) -> Generator:
    """
    执行任务，处理用户问题

    Args:
        question: 用户问题
    """
    # 记录用户问题
    agent = st.session_state.lang["agent"]
    st.session_state.logger.info(f"User: {question}")
    cypher_response, cypher_result, convert_data = None, None, None
    try:
        # 获取Cypher查询
        cypher_response = invoke_conversation(
            "cypher_conversation",
            {"question": question},
            config={"configurable": {"session_id": st.session_state.loaded_conversation_id}}
        )

    except Exception as e:
        error_msg = agent["model_response_error"].format(error=e)
        st.session_state.logger.error(error_msg)
        st.error(error_msg)

    # 解析响应
    if cypher_response:
        cypher_result = cypher_response.content
        st.session_state.logger.info(f"Cypher Response: {cypher_result}")
        if 'thought_process' in cypher_result and 'cypher_query' in cypher_result:
            try:
                cypher_result = json.loads(cypher_result)

                if cypher_result.get("thought_process") and cypher_result.get("cypher_query"):
                    msg = "正在实现查询功能："
                    st.session_state.logger.info(msg)
                    yield msg
                else:
                    cypher_result = cypher_response.content
                    cypher_result = (
                            agent["model_empty_response"]
                            + cypher_result
                            + agent["ask_again"]
                    )
            except:
                cypher_result = cypher_response.content
                cypher_result = (
                        agent["model_invalid_response"]
                        + cypher_result
                        + agent["ask_again"]
                )

        yield cypher_result


        # 检查是否需要Cypher查询
    if isinstance(cypher_result, dict):
        cypher_query = cypher_result['cypher_query']

        if cypher_query:
            try:
                query_tip = st.empty()
                msg = agent["querying_data"]
                st.session_state.logger.info(msg)
                query_tip.info(msg)

                convert_data = get_data(cypher_query, for_display=True)

                query_tip.empty()

                if convert_data is not None and not convert_data.empty:
                    yield convert_data
                else:
                    msg = agent["query_no_matches"]
                    st.info(msg)
                    st.session_state.logger.info(msg)
            except Exception as e:
                error_msg = agent["data_fetch_error"].format(error=e)
                st.session_state.logger.error(error_msg)
                st.error(error_msg)

    if convert_data is not None and not convert_data.empty:
        # 有查询结果，生成总结
        try:
            summary_tip = st.empty()
            msg = agent["summarizing_data"]
            st.session_state.logger.info(msg)
            summary_tip.info(msg)

            summary_result = summarize_dataframe(convert_data)

            third_question = (
                "请根据'summary_result'进行总结。\n"
                "请按照用户原始问题的语言回答；"
                "如果用户明确指定回答语言，优先使用指定语言。\n\n"
                f"用户原始问题：\n{question}\n\n"
                f"summary_result：\n{summary_result}"
            )
            # 获取答案
            try:
                answer_response =invoke_conversation(
                        "answer_conversation",
                        {"question": third_question},
                        config={"configurable": {"session_id": st.session_state.loaded_conversation_id}})

                answer_result = answer_response.content
                st.session_state.logger.info(f"Answer: {answer_result}")
                summary_tip.empty()
                yield answer_result
            except Exception as e:
                summary_tip.empty()
                error_msg = agent["answer_model_error"].format(error=e)
                st.session_state.logger.error(error_msg)
                st.error(error_msg)
        except Exception as e:
            error_msg = agent["summary_error"].format(error=e)
            st.session_state.logger.error(error_msg)
            st.error(error_msg)


def process_user_input(
    user_input: str,
    conversation_id: str,
    history_manager: HistoryManager,
):
    """处理用户输入并生成响应"""

    agent = st.session_state.lang["agent"]
    cypher_records = {}

    try:
        agent_generator = task_execution(user_input)

        for chunk in agent_generator:
            if isinstance(chunk, dict):
                if "thought_process" in chunk:
                    with st.expander(
                        agent["reasoning_process"],
                        expanded=False,
                    ):
                        render_content(chunk.get("thought_process", ""))

                if "cypher_query" in chunk:
                    with st.expander(
                        agent["cypher_query"],
                        expanded=False,
                    ):
                        st.code(
                            chunk.get("cypher_query", ""),
                            language="cypher",
                        )

                        json_exists, st.session_state.messages = (
                            history_manager.load_conversation(
                                st.session_state.loaded_conversation_id
                            )
                        )

                        if not json_exists:
                            st.error(agent["history_path_mismatch"])
                            break
                        else:
                            idx = len(st.session_state.messages) - 1
                            cypher_records[idx] = chunk.get(
                                "cypher_query",
                                "",
                            )

            elif isinstance(chunk, pd.DataFrame):
                msg = agent["query_result_hint"]
                st.session_state.logger.info(msg)
                st.info(msg)

                st.dataframe(chunk, use_container_width=True)

                excel_path = os.path.join(
                    st.session_state.file_path,
                    "records/table",
                )

                keep_idx = (
                    f"{st.session_state.loaded_conversation_id}_{idx}"
                )

                if "LIMIT 20" not in cypher_records[idx] or len(chunk) < 20:
                    st.info(agent["all_data_displayed"])

                if st.button(
                    agent["get_data"],
                    key=f"cypher_present_{idx}",
                    use_container_width=True,
                ):
                    if (
                        "LIMIT 20" in cypher_records[idx]
                        and len(chunk) >= 20
                    ):
                        try:
                            cypher_records_all = cypher_records[idx].replace(
                                "LIMIT 20",
                                "",
                            )

                            chunk = get_data(
                                cypher_records_all,
                                for_display=False,
                            )

                        except Exception as e:
                            st.warning(
                                agent["get_data_error"].format(error=e)
                            )
                            break

                    if isinstance(chunk, pd.DataFrame):
                        save_path = f"{excel_path}/{keep_idx}.xlsx"

                        chunk.to_excel(
                            save_path,
                            index=False,
                        )

                        st.success(
                            agent["data_saved"].format(path=save_path)
                        )

                        param = {
                            "data": chunk,
                            "conversation_id": (
                                st.session_state.loaded_conversation_id
                            ),
                            "idx": idx,
                        }

                        st.session_state.cleaning_dialog_params[keep_idx] = (
                            param
                        )

                        st.rerun()

            else:
                # 保留内部判断值，只转换显示文本。
                if chunk == "正在实现查询功能：":
                    chunk = agent["query_in_progress"]

                safe_chat(role_type="ai", content=chunk)

        json_exists, st.session_state.messages = (
            history_manager.load_conversation(conversation_id)
        )

        if not json_exists:
            st.error(agent["history_file_missing"])

    except Exception as e:
        error_msg = agent["task_execution_error"].format(error=e)
        st.session_state.logger.error(error_msg)
        st.error(error_msg)

# =================================================================================================== #
### 主程序 ###
# =================================================================================================== #
### Neo4j database connection
# 获取neo4j数据库字段，详细设置见".streamlit/secrets.toml"
NEO4J_URI = st.secrets['neo4j_credentials']['NEO4J_URI']
NEO4J_USERNAME = st.secrets['neo4j_credentials']['NEO4J_USERNAME']
NEO4J_PASSWORD = st.secrets['neo4j_credentials']['NEO4J_PASSWORD']
API_KEY = st.secrets['api_defaults']['API_KEY']


# Check the Neo4j database connection status
if "neo4j_status" not in st.session_state:
    st.session_state.neo4j_status = False

# Neo4j Database Messages
if "neo4j_messages" not in st.session_state:
    st.session_state.neo4j_messages = ""

# 尝试连接Neo4j数据库
try:
    graph = Neo4jGraph(
                    url=NEO4J_URI,
                    username=NEO4J_USERNAME,
                    password=NEO4J_PASSWORD,
                    database=NEO4J_USERNAME,
                    enhanced_schema=True
        )
    st.session_state.neo4j_status = True
    st.session_state.neo4j_messages = agent["neo4j_connected"]
    if "neo4j_graph" not in st.session_state:
        st.session_state.neo4j_graph = graph
except Exception as e:
    st.session_state.neo4j_status = False
    st.session_state.neo4j_messages = agent[
        "neo4j_connection_failed"
    ].format(error=e)

### Settings Parameters
# API Settings for AI Models
if "api_key" not in st.session_state:
    st.session_state.api_key = API_KEY

# URL Settings for AI Models
if "base_url" not in st.session_state:
    st.session_state.base_url = ""

# AI Model Settings
if "model" not in st.session_state:
    st.session_state.model = ""

# Model Settings Status
if "model_config" not in st.session_state:
    st.session_state.model_config = False

# Path to save the file
if "file_path" not in st.session_state:
    st.session_state.file_path = os.getcwd()

### Agent Status Parameters
# Creating New Dialogue Title
if "session_id" not in st.session_state:
    st.session_state.session_id = None
# Data Storage
if "messages" not in st.session_state:
    st.session_state.messages = []

# Current dialogue title
if "loaded_conversation_id" not in st.session_state:
    st.session_state.loaded_conversation_id = None

# if "conversation_modified" not in st.session_state:
#     st.session_state.conversation_modified = False

if "cypher_llm" not in st.session_state:
    st.session_state.cypher_llm = None

if "answer_llm" not in st.session_state:
    st.session_state.answer_llm = None

if "llm_kwargs" not in st.session_state:
    st.session_state.llm_kwargs = None

if "logger" not in st.session_state:
    st.session_state.logger = None

if "history" not in st.session_state:
    st.session_state.history = None

if "cypher_conversation" not in st.session_state:
    st.session_state.cypher_conversation = None

if "answer_conversation" not in st.session_state:
    st.session_state.answer_conversation = None

if "show_cleaning_dialog" not in st.session_state:
    st.session_state.show_cleaning_dialog = False

if "cleaning_dialog_params" not in st.session_state:
    st.session_state.cleaning_dialog_params = {}

if "dialog_triggered" not in st.session_state:
    st.session_state.dialog_triggered = None

if "cleaning_or_viz" not in st.session_state:
    st.session_state.cleaning_or_viz = None

if "viz_cleaned_data_params" not in st.session_state:
    st.session_state.viz_cleaned_data_params = {}

if "predefined_question" not in st.session_state:
    st.session_state.predefined_question = ""

# 初始化历史管理器
history_manager = get_history_manager(
    os.path.join(st.session_state.file_path, "records", "chat_history")
                                      )
# ====================================================================================================== #
st.markdown(
    """
    <style>
    div[data-testid="stSelectbox"] div[data-baseweb="select"] > div > div:first-child {
        flex: 1;
        text-align: center;
        justify-content: center;
    }
    </style>
    """,
    unsafe_allow_html=True
)

st.set_page_config(
    page_title="BMG Agent",
    page_icon="🌱",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.title(agent["main_title"])

left_col, right_col = st.columns(
    [9, 1],
    vertical_alignment="center"
)

with left_col:
    conversation_id = st.session_state.get("loaded_conversation_id")
    st.markdown(
        agent["current_conversation_id"].format(
            id=conversation_id or agent["no_conversation_id"]
        )
    )
with right_col:
    language_options = ["zh", "en"]
    lang_option = st.selectbox(
        "Language / 语言",
        options=language_options,
        index=language_options.index(st.session_state.load_lang),
        format_func=lambda x: "English" if x == "en" else "中文",
        key="lang_selector",
        label_visibility="collapsed"
    )

if lang_option != st.session_state.load_lang:
    st.session_state.load_lang = lang_option
    st.rerun()

st.session_state.lang = load_translations(st.session_state.load_lang)
agent = st.session_state.lang["agent"]

st.markdown("---")

# 提示数据库连接状态
if st.session_state.neo4j_status:
    st.sidebar.info(st.session_state.neo4j_messages)
else:
    st.warning(st.session_state.neo4j_messages)

# 验证模型是否连接成功
if st.session_state.model_config:
    st.sidebar.info(agent["model_connected"])
else:
    st.warning(agent["model_not_connected"])

os.makedirs(f"{st.session_state.file_path}/records/log", exist_ok=True)
os.makedirs(f"{st.session_state.file_path}/records/chat_history", exist_ok=True)
os.makedirs(f"{st.session_state.file_path}/records/table", exist_ok=True)
os.makedirs(f"{st.session_state.file_path}/records/graph", exist_ok=True)

# 1. 展示历史记录
with st.sidebar:
    st.markdown("---")
    st.markdown(agent["conversation_history"])

    all_conversations = history_manager.get_all_conversations()

    current_loaded = st.session_state.get("loaded_conversation_id")

    if current_loaded:
        st.info(
            agent["current_loaded"].format(id=current_loaded)
        )

    if all_conversations:
        for conv in all_conversations:
            with st.container():
                col1, col2, col3 = st.columns([3, 1, 1])

                with col1:
                    is_current = (
                        conv["id"]
                        == st.session_state.get("loaded_conversation_id")
                        or conv["id"]
                        == st.session_state.get("session_id")
                    )

                    if st.button(
                        f"{'▶️ ' if is_current else ''}{conv['title']}",
                        key=f"conv_{conv['id']}",
                        help=agent["load_conversation_help"].format(
                            time=conv["timestamp"]
                        ),
                        use_container_width=True,
                    ):
                        load_conversation(conv["id"], history_manager)

                with col2:
                    if st.button(
                        "👁️",
                        key=f"preview_{conv['id']}",
                        help=agent["preview_conversation_help"],
                        use_container_width=True,
                    ):
                        show_conversation_preview(conv)

                with col3:
                    if st.button(
                        "🗑️",
                        key=f"delete_{conv['id']}",
                        help=agent["delete_conversation_help"],
                        use_container_width=True,
                    ):
                        deleted_id = conv["id"]

                        if history_manager.delete_conversation(deleted_id):
                            if "chat_histories" in st.session_state:
                                st.session_state.chat_histories.pop(
                                    deleted_id,
                                    None,
                                )

                            if deleted_id == st.session_state.get(
                                "loaded_conversation_id"
                            ):
                                st.session_state.messages = []
                                st.session_state.loaded_conversation_id = None
                                st.session_state.session_id = None
                                st.session_state.logger = None
                                st.session_state.pop("history", None)

                            st.rerun()
                        else:
                            st.error(
                                agent["delete_conversation_failed"].format(
                                    title=conv["title"]
                                )
                            )
    else:
        st.info(agent["no_conversation_history"])

    col1, col2 = st.columns(2)

    with col1:
        if st.button(
            agent["new_conversation"],
            use_container_width=True,
        ):
            create_new_conversation()

    with col2:
        if st.button(
            agent["refresh_history"],
            use_container_width=True,
        ):
            st.rerun()

# 2. 展示已有聊天记录
cypher_records = {}

if st.session_state.messages:
    for idx, message in enumerate(st.session_state.messages):
        msg_type = message.get("type", "")
        data = message.get("data", "")

        if msg_type == "human" or msg_type == "HumanMessageChunk":
            # 保持原始内部提示词判断，兼容已有历史记录。
            if "请根据'summary_result'进行总结。" in data["content"]:
                continue
            else:
                safe_chat(
                    role_type="human",
                    content=data["content"],
                )

        elif msg_type == "ai" or msg_type == "AIMessageChunk":
            content = data.get("content", "")

            # 保留历史记录中的原始判断文本。
            if "正在实现查询功能：" in content:
                continue

            elif "thought_process" in content and "cypher_query" in content:
                try:
                    content = json.loads(content)

                    if (
                        content.get("thought_process")
                        and content.get("cypher_query")
                    ):
                        safe_chat(
                            role_type="ai",
                            content=agent["query_in_progress"],
                        )

                        if "thought_process" in content:
                            with st.expander(
                                agent["reasoning_process"],
                                expanded=False,
                            ):
                                render_content(
                                    content.get("thought_process", "")
                                )

                        if "cypher_query" in content:
                            with st.expander(
                                agent["cypher_query"],
                                expanded=False,
                            ):
                                st.code(
                                    content.get("cypher_query", ""),
                                    language="cypher",
                                )

                                cypher_records[idx] = content.get(
                                    "cypher_query",
                                    "",
                                )

                    else:
                        content = data.get("content", "")
                        content = (
                            agent["model_empty_response"]
                            + content
                            + agent["ask_again"]
                        )
                        safe_chat(role_type="ai", content=content)

                except Exception:
                    content = data.get("content", "")
                    content = (
                        agent["model_invalid_response"]
                        + content
                        + agent["ask_again"]
                    )
                    safe_chat(role_type="ai", content=content)

            else:
                safe_chat(role_type="ai", content=content)

            if isinstance(content, dict):
                cypher_query = cypher_records[idx]
                convert_data = get_data(
                    cypher_query,
                    for_display=True,
                )

                if convert_data is not None and not convert_data.empty:
                    st.info(agent["query_result_hint"])
                    st.dataframe(
                        convert_data,
                        use_container_width=True,
                    )

                    excel_path = os.path.join(
                        st.session_state.file_path,
                        "records/table",
                    )

                    keep_idx = (
                        f"{st.session_state.loaded_conversation_id}_{idx}"
                    )

                    save_path = f"{excel_path}/{keep_idx}.xlsx"

                    if (
                        "LIMIT 20" not in cypher_records[idx]
                        or len(convert_data) < 20
                    ):
                        st.info(agent["all_data_displayed"])

                    if st.button(
                        agent["get_data"],
                        key=f"cypher_present_{idx}",
                        use_container_width=True,
                    ):
                        if (
                            "LIMIT 20" in cypher_records[idx]
                            and len(convert_data) >= 20
                        ):
                            try:
                                cypher_records_all = (
                                    cypher_records[idx].replace(
                                        "LIMIT 20",
                                        "",
                                    )
                                )

                                convert_data = get_data(
                                    cypher_records_all,
                                    for_display=False,
                                )

                            except Exception as e:
                                st.warning(
                                    agent["get_data_error"].format(
                                        error=e
                                    )
                                )
                                continue

                        if isinstance(convert_data, pd.DataFrame):
                            convert_data.to_excel(
                                save_path,
                                index=False,
                            )

                            st.success(
                                agent["data_saved"].format(
                                    path=save_path
                                )
                            )

                            param = {
                                "data": convert_data,
                                "conversation_id": (
                                    st.session_state.loaded_conversation_id
                                ),
                                "idx": idx,
                            }

                            st.session_state.cleaning_dialog_params[
                                keep_idx
                            ] = param

                            st.rerun()

                    if keep_idx in st.session_state.cleaning_dialog_params:
                        st.success(
                            agent["data_saved"].format(path=save_path)
                        )

                        main_right_side, main_left_side = st.columns(2)

                        with main_right_side:
                            if st.button(
                                agent["data_analysis"],
                                key=f"clean_data_{idx}",
                                use_container_width=True,
                            ):
                                st.session_state.show_cleaning_dialog = True
                                st.session_state.dialog_triggered = keep_idx
                                st.session_state.cleaning_or_viz = "cleaning"
                                st.rerun()

                        with main_left_side:
                            output = BytesIO()

                            with pd.ExcelWriter(
                                output,
                                engine="openpyxl",
                            ) as writer:
                                st.session_state.cleaning_dialog_params[
                                    keep_idx
                                ]["data"].to_excel(
                                    writer,
                                    index=False,
                                )

                            excel_data = output.getvalue()

                            st.download_button(
                                label=agent["download_data"],
                                data=excel_data,
                                file_name=f"{keep_idx}.xlsx",
                                mime=(
                                    "application/vnd.openxmlformats-"
                                    "officedocument.spreadsheetml.sheet"
                                ),
                                key=f"download_data_{idx}",
                                use_container_width=True,
                            )

                    if keep_idx in st.session_state.viz_cleaned_data_params:
                        col1, col2, col3 = st.columns(3)

                        with col1:
                            if st.button(
                                agent["view_visualizations"],
                                key=f"viz_{idx}",
                                type="primary",
                                use_container_width=True,
                            ):
                                st.session_state.show_cleaning_dialog = True
                                st.session_state.dialog_triggered = keep_idx
                                st.session_state.cleaning_or_viz = "viz"
                                st.rerun()

                        with col2:
                            if st.button(
                                agent["save_cleaned_data"],
                                key=f"keep_cleaned_{idx}",
                                type="secondary",
                                use_container_width=True,
                            ):
                                cleaned_save_path = (
                                    f"{excel_path}/{keep_idx}_cleaned.xlsx"
                                )

                                st.session_state.viz_cleaned_data_params[
                                    keep_idx
                                ]["data"].to_excel(
                                    cleaned_save_path,
                                    index=False,
                                )

                                st.success(
                                    agent["cleaned_data_saved"].format(
                                        path=cleaned_save_path
                                    )
                                )

                        with col3:
                            output = BytesIO()

                            with pd.ExcelWriter(
                                output,
                                engine="openpyxl",
                            ) as writer:
                                st.session_state.viz_cleaned_data_params[
                                    keep_idx
                                ]["data"].to_excel(
                                    writer,
                                    index=False,
                                )

                            excel_data = output.getvalue()

                            st.download_button(
                                label=agent["download_cleaned_data"],
                                data=excel_data,
                                file_name=f"{keep_idx}_cleaned.xlsx",
                                mime=(
                                    "application/vnd.openxmlformats-"
                                    "officedocument.spreadsheetml.sheet"
                                ),
                                key=f"download_cleaned_data_{idx}",
                                use_container_width=True,
                            )
                else:
                    st.info(agent["query_no_matches"])

        else:
            st.error(
                agent["unknown_history_message"].format(
                    type=msg_type,
                    role=data.get("role"),
                )
            )
if st.session_state.show_cleaning_dialog is True and st.session_state.dialog_triggered is not None:
    if st.session_state.cleaning_or_viz == "cleaning":
        keep_idx = st.session_state.dialog_triggered
        show_data_cleaning_dialog(
            raw_data=st.session_state.cleaning_dialog_params[keep_idx]["data"],
            conversation_id=st.session_state.cleaning_dialog_params[keep_idx]["conversation_id"],
            idx=st.session_state.cleaning_dialog_params[keep_idx]["idx"]
        )
    elif st.session_state.cleaning_or_viz == "viz":
        keep_idx = st.session_state.dialog_triggered
        show_visualization_dialog(
            cleaned_data=st.session_state.viz_cleaned_data_params[keep_idx]["data"],
            excel_path=st.session_state.viz_cleaned_data_params[keep_idx]["excel_path"],
            conversation_id=st.session_state.viz_cleaned_data_params[keep_idx]["conversation_id"],
            idx=st.session_state.viz_cleaned_data_params[keep_idx]["idx"]
        )
    else:
        st.error(agent["dialog_open_error"])
    st.session_state.show_cleaning_dialog = False
    st.session_state.dialog_triggered = None
    st.session_state.cleaning_or_viz = None

# 4. 创建首页提示区域
welcome_placeholder = st.empty()
# 只有没有聊天记录时才显示
if not st.session_state.loaded_conversation_id:
    with welcome_placeholder.container():
        st.info(agent["welcome"])
    if st.button(
        agent["create_conversation"],
        use_container_width=True,
    ):
        create_new_conversation()
if st.session_state.loaded_conversation_id:
    if user_input := st.chat_input(agent["chat_placeholder"]):
        safe_chat(
            role_type="human",
            content=user_input,
        )
        process_user_input(
            user_input=user_input,
            conversation_id=st.session_state.loaded_conversation_id,
            history_manager=history_manager,
        )

# 处理预定义问题
with st.sidebar:
    st.markdown("---")
    with st.expander(agent["quick_start"]):
        question_keys = [
            "question_beech",
            "question_temperature",
            "question_max_er",
            "question_nonempty_properties",
            "question_steam_air",
        ]
        for question_key in question_keys:
            question = agent[question_key]
            if st.button(
                question,
                key=f"predef_{question_key}",
                use_container_width=True,
            ):
                st.session_state.predefined_question = question
                st.rerun()

if st.session_state.get("predefined_question"):
    input_to_process = st.session_state.predefined_question

    # 处理响应
    if st.session_state.neo4j_status and st.session_state.model_config:
        if st.session_state.loaded_conversation_id:
            # 显示用户消息
            safe_chat(role_type="human", content=input_to_process)

            process_user_input(user_input=input_to_process, conversation_id=st.session_state.loaded_conversation_id, history_manager=history_manager)
        else:
            create_new_conversation()

    else:
        st.error(agent["connection_failed"])

    st.session_state.predefined_question = ""