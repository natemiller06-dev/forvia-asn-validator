FORVIA Supplier Label Check v10.5 - Separate Camera Capture

Replace the existing pages/2_Supplier_Label_Check.py with the provided updated file (rename it to 2_Supplier_Label_Check.py).
Replace your repository root requirements.txt with the included requirements_v10_5.txt (rename it to requirements.txt).
Leave app.py, hu_rules.py, and pages/1_ASN_Packaging_Validator.py unchanged.

The new 2D and 1D camera controls use Streamlit camera_input: iPhone Safari opens a camera capture UI separately for each. Take a photograph and confirm; zxing-cpp decodes Data Matrix or Code 128 and saves the value to Streamlit session state. It is not a continuous live video scanner.
Manual entry and Save buttons are retained.
Clear Scans resets camera widgets and both saved barcodes without unloading the ASN or ZPP_PACK.

IMPORTANT: Test a real GTL Data Matrix. Some decoders may not preserve the required ASCII GS/RS/EOT. The application does NOT fabricate missing characters; the original strict GTL validation will fail if they are missing. Use manual entry or a scanner that preserves them if necessary.

To deploy on Streamlit Cloud: commit the two updated files to your GitHub repository. The app should redeploy automatically. Local Windows: pip install -r requirements.txt and restart Streamlit.
