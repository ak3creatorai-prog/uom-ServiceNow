"""Change reports UI, read-only JSON API and permission-gated exports."""
import csv
import io
import math
import re
from datetime import datetime, timezone
from flask import Blueprint, abort, g, render_template, request, Response, send_file
from .auth import login_required, roles_required
from .change_configuration import api_access, result
from .services import change_reporting_service as svc
from .reports import _safe_cell

bp=Blueprint('change_reports',__name__,url_prefix='/changes/reports')
api=Blueprint('change_reports_api',__name__,url_prefix='/api/v1/changes/reports')

def load(kind):
    try:return svc.report(g.current_user,request.args,kind)
    except svc.ReportError as e:abort(400,str(e))

def paged(data):
    page=max(1,min(request.args.get('page',1,type=int),100000))
    length=len(data['rows'])
    return page,max(1,math.ceil(length/25)),data['rows'][(page-1)*25:page*25]

@bp.get('/')
@login_required
def index():
    kind=request.args.get('kind','details')
    data=load(kind)
    page,pages,rows=paged(data)
    return render_template('changes/reports.html',**{**data,'rows':rows},page=page,pages=pages,
        total_rows=len(data['rows']),kinds=svc.KINDS,enums=svc.ENUMS)

@api.get('')
@api_access(admin=False)
def index_api():
    kind=request.args.get('kind','details')
    try:data=svc.report(g.current_user,request.args,kind)
    except svc.ReportError as e:return result(message=str(e),status=400)
    page,pages,rows=paged(data)
    return result(dict(kind=kind,filters=data['filters'],headers=data['headers'],items=[
        dict(ticketId=id,values=values) for id,values in rows],matchedChanges=data['matched'],
        totalRows=len(data['rows']),page=page,pages=pages,analytics=data['analytics']))

# Excel cells have a 32,767 character limit. Split long values across labelled
# continuation columns for both export formats rather than silently truncate.
def export_matrix(headers,rows):
    def normalize(v):
        if v is None:return ''
        if isinstance(v,(int,float,bool)):return v
        # XML-forbidden control characters use explicit escaped representations.
        return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]',lambda m:'\\u%04x'%ord(m.group()),str(v))
    normalized=[[normalize(v) for v in row] for row in rows]
    # Count UTF-16 units conservatively: supplementary characters use two.
    sizes=[max([1]+[math.ceil(len(row[i])/15000) for row in normalized if isinstance(row[i],str)])
           for i in range(len(headers))]
    expanded=[label if number==0 else f'{label} (part {number+1})'
        for label,size in zip(headers,sizes) for number in range(size)]
    def safe(row):
        out=[]
        for value,size in zip(row,sizes):
            parts=[value[i:i+15000] for i in range(0,len(value),15000)] if isinstance(value,str) else [value]
            out.extend([_safe_cell(p) if isinstance(p,str) else p for p in parts]+['']*(size-len(parts)))
        return out
    return expanded,[safe(row) for row in normalized]

@bp.get('/export/<kind>/<fmt>')
@roles_required('ADMIN','AGENT')
def export(kind,fmt):
    if kind not in svc.KINDS or fmt not in ('csv','xlsx'):abort(404)
    data=load(kind)
    headers,rows=export_matrix(data['headers'],[row for _,row in data['rows']])
    filename='unow-change-'+kind+'-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
    if fmt=='csv':
        output=io.StringIO()
        writer=csv.writer(output)
        writer.writerow(headers);writer.writerows(rows)
        return Response('\ufeff'+output.getvalue(),mimetype='text/csv; charset=utf-8',
            headers={'Content-Disposition':f'attachment; filename="{filename}.csv"','Cache-Control':'no-store'})
    from openpyxl import Workbook
    from openpyxl.styles import Font,PatternFill
    from openpyxl.utils import get_column_letter
    wb=Workbook();ws=wb.active;ws.title='Change report'
    ws.append(headers)
    for cell in ws[1]:cell.fill=PatternFill('solid',fgColor='344B3A');cell.font=Font(color='FFFFFF',bold=True)
    for row in rows:ws.append(row)
    ws.freeze_panes='C2';ws.auto_filter.ref=ws.dimensions
    for i,label in enumerate(headers,1):ws.column_dimensions[get_column_letter(i)].width=min(46,max(18,len(label)+3))
    output=io.BytesIO();wb.save(output);output.seek(0)
    return send_file(output,as_attachment=True,download_name=filename+'.xlsx',
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',max_age=0)
