import html
import streamlit as st

st.set_page_config(
    page_title="BMG Introduction",
    page_icon="📖",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ============================================================
# 页面样式
# ============================================================

st.markdown(
    """
    <style>
        /* 右侧目录 */
        div[data-testid="stColumn"]:has(.intro-toc) {
            position: sticky;
            top: 5rem;
            align-self: flex-start;
            height: fit-content;
            z-index: 10;
        }

        .intro-toc {
            padding: 1rem;
            border: 1px solid rgba(128, 128, 128, 0.35);
            border-radius: 0.6rem;
            background-color: rgba(128, 128, 128, 0.05);
        }

        .intro-toc-title {
            font-size: 0.75rem;
            font-weight: 700;
            letter-spacing: 0.08em;
            color: #808495;
            margin-bottom: 0.8rem;
        }

        .intro-toc a {
            display: block;
            padding: 0.32rem 0;
            color: inherit;
            text-decoration: none;
            font-size: 0.9rem;
            line-height: 1.4;
        }

        .intro-toc a:hover {
            color: #4F8BF9;
            text-decoration: underline;
        }

        .intro-toc hr {
            border: none;
            border-top: 1px solid rgba(128, 128, 128, 0.25);
            margin: 0.75rem 0;
        }

        /* 避免锚点标题被顶部区域遮挡 */
        h2, h3 {
            scroll-margin-top: 5rem;
        }

        /* 小屏幕下取消目录固定 */
        @media (max-width: 768px) {
            div[data-testid="stColumn"]:has(.intro-toc) {
                position: static;
            }
        }
    </style>
    """,
    unsafe_allow_html=True,
)


# ============================================================
# 页面标题
# ============================================================

intro = st.session_state.lang["intro"]

st.title(intro["title"])
st.markdown(intro["subtitle"])
st.caption(intro["page_caption"])

st.markdown("---")


# ============================================================
# 页面布局
# ============================================================

content_col, toc_col = st.columns([4, 1], gap="large")


with toc_col:
    st.markdown(
        f"""
<div class="intro-toc">
<div class="intro-toc-title">{html.escape(intro["toc_title"])}</div>
<a href="#overview">{html.escape(intro["overview"])}</a>
<a href="#features">{html.escape(intro["features"])}</a>
<a href="#quick-start">{html.escape(intro["quick_start"])}</a>
<a href="#ask-questions">{html.escape(intro["ask_questions"])}</a>
<a href="#save-and-analysis">{html.escape(intro["save_and_analysis"])}</a>
<a href="#knowledge-graph">{html.escape(intro["knowledge_graph"])}</a>
<a href="#conversation-history">{html.escape(intro["conversation_history"])}</a>
<hr>
<a href="#example-questions">{html.escape(intro["example_questions"])}</a>
<a href="#notes">{html.escape(intro["notes"])}</a>
<a href="#faq">{html.escape(intro["faq"])}</a>
</div>
        """,
        unsafe_allow_html=True,
    )


with content_col:
    # ========================================================
    # 应用概览
    # ========================================================

    st.header(intro["overview"], anchor="overview")
    st.markdown(intro["overview_content"])
    st.info(intro["overview_info"])

    st.markdown("---")

    # ========================================================
    # 主要功能
    # ========================================================

    st.header(intro["features"], anchor="features")

    feature_col1, feature_col2 = st.columns(2, gap="medium")

    with feature_col1:
        with st.container(border=True):
            st.markdown(intro["feature_query_title"])
            st.markdown(intro["feature_query_content"])

        with st.container(border=True):
            st.markdown(intro["feature_analysis_title"])
            st.markdown(intro["feature_analysis_content"])

        with st.container(border=True):
            st.markdown(intro["feature_save_title"])
            st.markdown(intro["feature_save_content"])

    with feature_col2:
        with st.container(border=True):
            st.markdown(intro["feature_graph_title"])
            st.markdown(intro["feature_graph_content"])

        with st.container(border=True):
            st.markdown(intro["feature_converter_title"])
            st.markdown(intro["feature_converter_content"])

        with st.container(border=True):
            st.markdown(intro["feature_conversation_title"])
            st.markdown(intro["feature_conversation_content"])

    st.markdown("---")

    # ========================================================
    # 快速开始
    # ========================================================

    st.header(intro["quick_start"], anchor="quick-start")

    st.subheader(intro["check_connection_title"])
    st.markdown(intro["check_connection_content"])

    st.subheader(intro["configure_model_title"])
    st.markdown(intro["configure_model_content"])
    st.caption(intro["configure_model_caption"])

    st.subheader(intro["save_path_title"])
    st.markdown(intro["save_path_content"])

    st.subheader(intro["create_conversation_title"])
    st.markdown(intro["create_conversation_content"])

    st.markdown("---")

    # ========================================================
    # 自然语言查询
    # ========================================================

    st.header(intro["ask_questions"], anchor="ask-questions")
    st.markdown(intro["ask_questions_content"])
    st.warning(intro["ask_questions_warning"])

    st.markdown("---")

    # ========================================================
    # 数据保存与分析
    # ========================================================

    st.header(intro["save_and_analysis"], anchor="save-and-analysis")

    st.subheader(intro["save_results_title"])
    st.markdown(intro["save_results_content"])
    st.warning(intro["save_results_warning"])

    st.subheader(intro["clean_analysis_title"])
    st.markdown(intro["clean_analysis_content"])

    with st.expander(intro["cleaning_rules_title"]):
        st.markdown(intro["cleaning_rules_content"])

    st.info(intro["analysis_info"])

    st.markdown("---")

    # ========================================================
    # 知识图谱
    # ========================================================

    st.header(intro["knowledge_graph"], anchor="knowledge-graph")
    st.markdown(intro["graph_content"])

    st.subheader(intro["default_graph_title"])
    st.markdown(intro["default_graph_content"])

    st.subheader(intro["convert_graph_title"])
    st.markdown(intro["convert_graph_content"])

    st.info(intro["graph_info"])
    st.warning(intro["graph_warning"])

    st.markdown("---")

    # ========================================================
    # 对话历史
    # ========================================================

    st.header(intro["conversation_history"], anchor="conversation-history")
    st.markdown(intro["history_content"])

    st.markdown("---")

    # ========================================================
    # 示例问题
    # ========================================================

    st.header(intro["example_questions"], anchor="example-questions")
    st.markdown(intro["examples_content"])
    st.caption(intro["examples_caption"])

    st.markdown("---")

    # ========================================================
    # 使用注意事项
    # ========================================================

    st.header(intro["notes"], anchor="notes")
    st.markdown(intro["notes_content"])

    st.markdown("---")

    # ========================================================
    # 常见问题
    # ========================================================

    st.header(intro["faq"], anchor="faq")

    with st.expander(intro["faq_create_title"]):
        st.markdown(intro["faq_create_content"])

    with st.expander(intro["faq_model_title"]):
        st.markdown(intro["faq_model_content"])

    with st.expander(intro["faq_cypher_title"]):
        st.markdown(intro["faq_cypher_content"])

    with st.expander(intro["faq_no_graph_title"]):
        st.markdown(intro["faq_no_graph_content"])

    with st.expander(intro["faq_no_data_title"]):
        st.markdown(intro["faq_no_data_content"])

    with st.expander(intro["faq_history_title"]):
        st.markdown(intro["faq_history_content"])

    st.markdown("---")
    st.caption(intro["footer"])