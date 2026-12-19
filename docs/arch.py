from PIL import Image, ImageDraw, ImageFont
W,H=1800,1000
im=Image.new('RGB',(W,H),'#F7F7F5'); d=ImageDraw.Draw(im)
fp='/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'
F=lambda s:ImageFont.truetype(fp,s)
def box(x,y,w,h,title,sub,fill,ink='#141413'):
    d.rounded_rectangle((x,y,x+w,y+h),18,fill=fill,outline='#141413',width=3)
    d.text((x+20,y+16),title,font=F(30),fill=ink)
    yy=y+60
    for line in sub:
        d.text((x+20,yy),line,font=F(21),fill='#3d3d3a'); yy+=30
def arrow(x1,y1,x2,y2,label='',off=(0,-30)):
    d.line((x1,y1,x2,y2),fill='#141413',width=4)
    import math
    a=math.atan2(y2-y1,x2-x1)
    for s in (2.6,-2.6):
        d.line((x2,y2,x2-22*math.cos(a+s/6),y2-22*math.sin(a+s/6)),fill='#141413',width=4)
    if label: d.text(((x1+x2)/2+off[0],(y1+y2)/2+off[1]),label,font=F(18),fill='#3B5BFD',anchor='mm')
d.text((60,40),'Hold the Line — architecture',font=F(44),fill='#141413')
d.text((60,100),'The language model never decides amounts or eligibility: the rules engine does, with the legal citation attached.',font=F(22),fill='#5E5E5A')
box(40,200,280,150,'Passenger',['phone or browser','(Twilio Voice JS)'],'#FFFFFF')
box(440,180,480,210,'Twilio Programmable Voice',['TwiML webhooks','ConversationRelay (STT/TTS)','Conference + sendDigits, SMS'],'#EEF1FF')
box(1060,180,380,210,'App server (FastAPI)',['/voice/advocate  /voice/client','/relay WebSocket','/board live view'],'#FFFFFF')
box(1060,480,380,200,'Advocate agent (LLM)',['collects facts','calls tools only','speaks results'],'#FFFFFF')
box(1500,480,280,200,'Rules engine',['US DOT 14 CFR 260','EU 261 / UK 261','Canada APPR'],'#E9F6EE')
box(440,480,480,200,'Airline line (demo)',['Gatebound Airways (fictional)','phone menu -> hold -> Margo','demo counterparty for judges'],'#FFF4E5')
box(1060,780,380,150,'Live board',['facts, menu, hold, agent,','connected — for judges'],'#FFFFFF')
arrow(320,275,440,275,'call')
arrow(920,285,1060,285,'webhook/WS')
arrow(1250,390,1250,480,'')
arrow(1440,600,1500,600,'tool',(0,-24))
arrow(1060,620,920,620,'outbound',(0,-26))
arrow(1250,680,1250,780,'')
d.text((60,940),'Outbound AI calls go only to the consenting caller and demo lines we own. Every call opens with "this is an AI assistant".',font=F(21),fill='#5E5E5A')
im.save(__import__('os').path.join(__import__('os').path.dirname(__file__),'architecture.png'))
