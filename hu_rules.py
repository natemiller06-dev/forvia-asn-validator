"""Shared HU group business rules."""
def norm(v):
    v=str(v or '').strip().upper()
    return str(int(v)) if v.isdigit() else v.lstrip('0') or '0'
def check_hu(material,main,second,masters,pac,cps):
    main=str(main or '').upper(); second=str(second or '').upper()
    if main!='UMS' and (main,second)!=('UM','UC'): return []
    prefix=f'HU STRUCTURE ERROR | {material} | {cps}: '
    errors=[]
    if not masters: return [prefix+'Missing RFF+AAT / GIR+ML pairing.']
    for m in masters:
        ref=str(m.get('label','')).strip(); boxes=[str(x).strip() for x in m.get('boxes',[]) if str(x).strip()]
        if not ref or not boxes: errors.append(prefix+'Missing RFF+AAT or GIR+ML.'); continue
        if main=='UMS':
            if len(boxes)!=1: errors.append(prefix+f'UMS needs one GIR per RFF; {ref} has {len(boxes)} GIR IDs.')
            elif norm(ref)!=norm(boxes[0]): errors.append(prefix+f'UMS RFF and GIR must match (leading zeros ignored): {ref} vs {boxes[0]}.')
        elif any(norm(ref)==norm(x) for x in boxes): errors.append(prefix+f'UM/UC parent RFF {ref} must differ from every GIR child.')
    if main=='UMS' and pac!=len(masters): errors.append(prefix+f'UMS PAC count {pac} differs from {len(masters)} RFF/GIR pairs.')
    return errors
