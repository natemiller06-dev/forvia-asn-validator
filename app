import streamlit as st
st.set_page_config(page_title='FORVIA Validators v10.3', page_icon='📦', layout='wide')
st.title('FORVIA ASN & Supplier Label Validators v10.3')
st.page_link('pages/1_ASN_Packaging_Validator.py', label='ASN Packaging Compliance Validator', icon='📦')
st.page_link('pages/2_Supplier_Label_Check.py', label='Supplier Label Check (BerryWing compatible)', icon='📱')
