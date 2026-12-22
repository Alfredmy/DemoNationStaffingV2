import streamlit as st

# import sys
# import streamlit as st
# st.write("Python 路径:", sys.executable)
# st.write("模块搜索路径:", sys.path)



st.set_page_config(
    page_title="AI Development", layout="wide",
    page_icon="👋"
)

with open( "tools/styles.css" ) as css:
    st.markdown( f'<style>{css.read()}</style>' , unsafe_allow_html= True)


st.logo("KPMG_NoCP_Blue_RGB_V2_280.png", icon_image="KPMG_NoCP_White_RGB_V2_277.png",size="large")

home= st.Page("pages/home.py", title="Introduction")
page_1= st.Page("pages/Sample 1.py", title="Sample 1", icon="⭐")
page_2 = st.Page("pages/Sample2.py", title="Sample 2", icon="⭐")


pg = st.navigation({
    "Home":[home],
    "Modeling":[page_1],
    "Services":[page_2]
})


# st.image('logo.png', width=100)
st.markdown('''
<div class="main-header">
<h1>Welcome to Series App!</h1>
</div>
''', unsafe_allow_html=True)
st.divider()

st.sidebar.header('About')
st.sidebar.write('Feel free to contact D&A Hub if any questions.')

pg.run()