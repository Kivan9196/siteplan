"""Desktop shell for siteplan. Geometry is independent of command construction."""
import tkinter as tk
from tkinter import ttk

INK = '#132f3b'
MUTED = '#526b77'
PAPER = '#ffffff'
BASE = '#eff4f5'
LINE = '#d8e3e5'
ACCENT = '#007664'
DEEP = '#103641'
MINT = '#b5f0dc'
FONT = '맑은 고딕'


def _checks(root, style):
    """Use the same high-contrast tick on all Windows themes."""
    if 'SitePlan.indicator' in style.element_names():
        return

    def icon(edge, fill, tick=False):
        image = tk.PhotoImage(master=root, width=22, height=18)
        for pad, color in ((0, edge), (1, fill)):
            x, y, n = 1 + pad, 1 + pad, 16 - 2 * pad
            image.put(color, to=(x + 1, y, x + n - 1, y + n))
            image.put(color, to=(x, y + 1, x + n, y + n - 1))
        if tick:
            for i in range(10):
                x, y = 4 + i, 11 - abs(i - 3)
                image.put(PAPER, to=(x, y, x + 2, y + 2))
        return image

    root._check_images = (
        icon('#96b0b7', PAPER), icon(ACCENT, ACCENT, True),
        icon('#a6b9bc', '#a6b9bc', True), icon('#cbd9db', BASE),
        icon(ACCENT, '#e2f4ef'))
    empty, checked, dimmed, disabled, hover = root._check_images
    style.element_create('SitePlan.indicator', 'image', empty,
                         ('disabled', 'selected', dimmed), ('disabled', disabled),
                         ('selected', checked), ('active', hover), sticky='w')
    style.layout('TCheckbutton', [
        ('Checkbutton.padding', {'sticky': 'nswe', 'children': [
            ('SitePlan.indicator', {'side': 'left', 'sticky': 'w'}),
            ('Checkbutton.focus', {'side': 'left', 'sticky': 'w', 'children': [
                ('Checkbutton.label', {'sticky': 'nswe'})]})]})])


def theme(root):
    style = ttk.Style(root)
    style.theme_use('clam')
    root.configure(background=BASE)
    body = (FONT, -14)
    bold = (FONT, -14, 'bold')
    root.option_add('*TCombobox*Listbox.font', body)
    root.option_add('*TCombobox*Listbox.selectBackground', ACCENT)
    style.configure('.', font=body, background=PAPER, foreground=INK, focuscolor=ACCENT,
                    bordercolor=LINE, lightcolor=PAPER, darkcolor=PAPER, troughcolor=BASE)
    style.configure('Base.TFrame', background=BASE)
    style.configure('Line.TFrame', background=LINE)
    style.configure('TSeparator', background=LINE)
    for name, size, color, weight in [
            ('Title', 19, INK, 'bold'), ('Field', 14, INK, 'bold'),
            ('Help', 13, MUTED, 'normal'), ('Accent', 14, ACCENT, 'bold'),
            ('Note', 13, ACCENT, 'normal'), ('Small', 12, MUTED, 'normal')]:
        style.configure(name+'.TLabel', font=(FONT, -size, weight), foreground=color)
    style.configure('TLabel', background=PAPER, foreground=INK)
    style.configure('TLabelframe', borderwidth=1, relief='solid', bordercolor=LINE)
    style.configure('TLabelframe.Label', font=bold, foreground=INK)
    style.configure('TButton', anchor='center', padding=(10, 7), width=0,
                    borderwidth=1, relief='flat', focusthickness=1)
    for name, bg, fg, hover, press, edge, font in [
            ('TButton', PAPER, INK, '#edf6f4', '#d2eee7', '#c6d6d9', body),
            ('Action.TButton', ACCENT, PAPER, '#006855', '#005342', ACCENT, bold),
            ('Soft.TButton', '#e1f4ef', '#006552', '#d0efe7', '#b7e0d6', '#d7eee9', bold),
            ('Quiet.TButton', PAPER, MUTED, '#eef5f5', '#e1eeee', PAPER, (FONT,-13)),
            ('Nav.TButton', PAPER, MUTED, '#eff7f5', '#dfefec', PAPER, bold),
            ('Selected.TButton', PAPER, ACCENT, '#ebf7f3', '#dfefec', PAPER, bold)]:
        style.configure(name, background=bg, foreground=fg, bordercolor=edge,
                        relief='raised' if name=='TButton' else 'flat',
                        lightcolor=bg, darkcolor=bg, font=font,
                        focuscolor=MINT if name=='Action.TButton' else ACCENT)
        colors = [('disabled', '#f2f5f6'), ('pressed', press), ('active', hover)]
        style.map(name, background=colors, lightcolor=colors, darkcolor=colors,
                  bordercolor=[('disabled', '#e7eded'), ('pressed', press), ('active', ACCENT)],
                  foreground=[('disabled', '#85999f'), ('!disabled', fg)])
    style.configure('Nav.TButton', padding=(2, 12))
    style.configure('Selected.TButton', padding=(2, 12))
    style.configure('Quiet.TButton', padding=(7,5))
    style.configure('Action.TButton', padding=(17,9))
    for key in ('TEntry','TCombobox'):
        style.configure(key, padding=(8,7), fieldbackground='#fbfdfd',
                        bordercolor='#c1d2d6', arrowsize=15, arrowcolor=ACCENT,
                        insertcolor=INK, selectbackground=ACCENT, selectforeground=PAPER)
        style.map(key, fieldbackground=[('disabled', BASE), ('readonly', '#f8fbfb')],
                  foreground=[('disabled','#71878f'), ('readonly', INK)],
                  selectbackground=[('readonly','#e3f3ef')],
                  selectforeground=[('readonly',INK)],
                  bordercolor=[('focus',ACCENT), ('active','#73ab9f')],
                  lightcolor=[('focus',ACCENT)], darkcolor=[('focus',ACCENT)],
                  background=[('readonly', '#f4f9f9')])
    _checks(root, style)
    style.configure('TCheckbutton', padding=(0,4))
    style.map('TCheckbutton', background=[('active', PAPER)], foreground=[('disabled','#82969d')])
    style.configure('Vertical.TScrollbar', width=13, arrowsize=12, background='#bed0d3',
                    arrowcolor=MUTED, troughcolor=BASE, bordercolor=BASE)
    style.configure('Horizontal.TProgressbar', background='#12a789', troughcolor=BASE,
                    lightcolor=ACCENT, darkcolor=ACCENT, borderwidth=0, thickness=3)


def banner(parent, version):
    c = tk.Canvas(parent, height=86, background=DEEP, highlightthickness=0)
    c.grid(row=0, column=0, sticky='ew')
    # Cadastral motif. The highlighted lot is illustrative, never a selected site.
    def paint(e):
        c.delete('all')
        x0 = e.width-315
        def pt(x,y):
            return x0+x+.42*y, y-.20*x+17
        def poly(pts, fill, edge, width=1):
            c.create_polygon(*[pt(*p) for p in pts],fill=fill,outline=edge,width=width)
        for i in range(-2,6):
            for j in range(-1,5):
                x,y = (i*85 + (j%2)*25, j*40)
                a = x+42+(i+j)%3*5
                clr = ('#23505a','#265763','#2a5c66','#31636b')[max(0,min(i,3))]
                for l,r in [(x,a),(a,x+85)]:
                    poly([(l+2,y+2),(r-2,y+2),(r-2,y+38),(l+2,y+38)],
                         '#153f49' if (i+j)%3 else DEEP,clr)
        poly([(-105,39),(390,39),(390,48),(-105,48)],DEEP,'#42717a')
        poly([(98,-25),(112,-25),(160,175),(146,175)],DEEP,'#42717a')
        poly([(126,51),(185,51),(185,85),(140,85),(134,80)],'#217e73','#91eed0',2)
        x,y = pt(155,66)
        c.create_oval(x-8,y-3,x+8,y+3,outline=MINT)
        c.create_polygon(x-9,y-17,x+9,y-17,x,y-3,fill=MINT)
        c.create_oval(x-11,y-31,x+11,y-9,fill=MINT,outline='')
        c.create_oval(x-4,y-24,x+4,y-16,fill=DEEP,outline='')
        # Layer mark and product wordmark
        for dy,color in [(12,'#428b8a'),(6,'#69cdb3'),(0,MINT)]:
            c.create_polygon(24,36+dy,45,25+dy,66,36+dy,45,47+dy,fill=color,outline=DEEP,width=2)
        c.create_line(36,30,45,36,56,31,fill=DEEP,width=2)
        c.create_line(45,36,45,46,fill=DEEP,width=2)
        wordmark = c.create_text(82,41,anchor='w',text='지적도 및 대지 생성',font=(FONT,-25,'bold'),
                                 fill=PAPER,tags='wordmark')
        c.create_text(c.bbox(wordmark)[2]+10,45,anchor='w',text=f'v{version}',
                      font=(FONT,-14,'bold'),fill=MINT,tags='version')
    c.bind('<Configure>',paint)
    return c


def card(parent, row, title='', hint=''):
    edge=ttk.Frame(parent,style='Line.TFrame',padding=1)
    edge.grid(row=row,column=0,sticky='ew',pady=(0,12))
    edge.columnconfigure(0,weight=1)
    sheet=ttk.Frame(edge,padding=(20,16))
    sheet.grid(sticky='ew')
    sheet.columnconfigure(0, weight=1)
    if title:
        ttk.Label(sheet,text=title,style='Title.TLabel').grid(row=0,column=0,sticky='w')
        if hint:
            ttk.Label(sheet,text=hint,style='Help.TLabel',wraplength=650).grid(
                row=1,column=0,sticky='w',pady=(3,0))
    body=ttk.Frame(sheet)
    body.grid(row=2,column=0,sticky='ew',pady=(12 if title else 0,0))
    return body


def strip(parent, row, top=0):
    box=ttk.Frame(parent)
    box.grid(row=row,column=0,sticky='ew',pady=(top,0))
    return box


def button(parent, text, command, kind='', **kw):
    b=ttk.Button(parent,text=text,command=command,
                 style=kind+'.TButton' if kind else 'TButton',cursor='hand2',**kw)
    b.pack(side='left',padx=(0,7))
    return b


def fold(parent, row, title, caption):
    panel=card(parent,row)
    panel.columnconfigure(0, weight=1)
    head=strip(panel,0)
    body=ttk.Frame(panel)
    body.grid(row=1,column=0,sticky='ew',pady=(14,0))
    body.columnconfigure(0,weight=1)
    body.grid_remove()
    def toggle():
        if body.grid_info():
            body.grid_remove()
            knob.configure(text=title+'  ＋')
        else:
            body.grid()
            knob.configure(text=title+'  －')
    knob=button(head,title+'  ＋',toggle,'Soft')
    ttk.Label(head,text=caption,style='Help.TLabel',wraplength=400).pack(side='left',padx=6)
    return body


class Shell:
    """Keep navigation and the live status outside the scrolling page."""
    def __init__(self, app, version):
        self.app=app
        root=app.winfo_toplevel()
        theme(root)
        app.configure(style='Base.TFrame')
        self.banner = banner(app,version)
        nav=ttk.Frame(app)
        nav.grid(row=1,column=0,sticky='ew')
        self.tabs=[]
        for i,name in enumerate(('작업본 만들기','CAD 경계','도면 만들기','대지 모델링')):
            nav.columnconfigure(i,weight=1,uniform='tab')
            btn=ttk.Button(nav,text=f'0{i+1}   {name}',style='Nav.TButton',cursor='hand2',
                           command=lambda j=i:self.select(j))
            btn.grid(row=0,column=i,sticky='ew')
            bar=tk.Frame(nav,height=3,bg=LINE)
            bar.grid(row=1,column=i,sticky='ew')
            self.tabs.append((btn,bar))
            root.bind(f'<Control-Key-{i+1}>',lambda e,j=i:self.select(j),add='+')
        app.rowconfigure(2,weight=1)
        area=ttk.Frame(app,style='Base.TFrame')
        area.grid(row=2,column=0,sticky='nsew')
        area.columnconfigure(0,weight=1)
        area.rowconfigure(0,weight=1)
        self.canvas=c=tk.Canvas(area,background=BASE,highlightthickness=0,borderwidth=0,
                                height=1,width=1,yscrollincrement=1)
        c.grid(row=0,column=0,sticky='nsew')
        self.rail=ttk.Scrollbar(area,orient='vertical',command=c.yview)
        c.configure(yscrollcommand=self.rail.set)
        self.host=ttk.Frame(c,style='Base.TFrame',padding=(20,17,20,5))
        self.host.columnconfigure(0,weight=1)
        self.window=c.create_window(0,0,window=self.host,anchor='nw')
        self.host.bind('<Configure>',self.resize)
        c.bind('<Configure>',self.resize)
        root.bind('<MouseWheel>',self.wheel,add='+')
        root.bind('<FocusIn>',self.reveal,add='+')
        self.pages=[]
        self.current=None
        self.offsets=[0]*4
        for _ in self.tabs:
            f=ttk.Frame(self.host,style='Base.TFrame')
            f.columnconfigure(0,weight=1)
            self.pages.append(f)

    def resize(self,event=None):
        c=self.canvas
        width=c.winfo_width()
        if width < 20:
            return
        if int(c.itemcget(self.window, "width")) != width:
            c.itemconfigure(self.window, width=width)
        height=self.host.winfo_reqheight()
        c.configure(scrollregion=(0,0,width,height))
        if height>c.winfo_height() and not self.rail.grid_info():
            self.rail.grid(row=0,column=1,sticky='ns')
        elif height<=c.winfo_height() and self.rail.grid_info():
            self.rail.grid_remove()

    def wheel(self,e):
        if e.widget.winfo_toplevel()!=self.app.winfo_toplevel():
            return
        if e.widget.winfo_class() not in ('Text','Listbox','TSpinbox','TCombobox'):
            self.canvas.yview_scroll(-int(e.delta/120*54),'units')

    def reveal(self,e):
        c=self.canvas
        if not str(e.widget).startswith(str(self.host)+'.') or not e.widget.winfo_ismapped():
            return
        y=e.widget.winfo_rooty()-c.winfo_rooty()
        bottom=y+e.widget.winfo_height()-c.winfo_height()
        if y<0 or bottom>0:
            c.yview_scroll(y-10 if y<0 else bottom+10,'units')

    def select(self,index):
        if self.current==index:
            return
        if self.current is not None:
            self.offsets[self.current]=self.canvas.yview()[0]
            self.pages[self.current].grid_remove()
        self.current=index
        for i,(btn,bar) in enumerate(self.tabs):
            btn.configure(style='Selected.TButton' if i==index else 'Nav.TButton')
            bar.configure(bg=ACCENT if i==index else LINE)
        self.pages[index].grid(row=1,column=0,sticky='ew')
        self.work.grid(row=2 if index==0 else 0,column=0,sticky='ew')
        self.work_label.configure(text='이어서 작업' if index==0 else '선택한 작업본')
        for part in self.work_more:
            if index==0:
                part.grid()
            else:
                part.grid_remove()
        self.app.update_idletasks()
        self.resize()
        self.canvas.yview_moveto(self.offsets[index])
        if self.app.focus_get() and not self.app.focus_get().winfo_ismapped():
            self.tabs[index][0].focus_set()

    def footer(self):
        app=self.app
        box=ttk.Frame(app)
        box.grid(row=3,column=0,sticky='ew')
        box.columnconfigure(0,weight=1)
        self.progress=ttk.Progressbar(box,mode='indeterminate')
        self.progress.grid(row=0,column=0,sticky='ew')
        self.progress.grid_remove()
        line=ttk.Frame(box,padding=(18,8))
        line.grid(row=1,column=0,sticky='ew')
        app.status=ttk.Label(line, text='준비됨',style='Accent.TLabel',width=22,wraplength=169,justify='left')
        app.status.pack(side='left')
        self.stop=ttk.Button(line,text='중지',style='Quiet.TButton',command=app.runner.stop,state='disabled')
        self.stop.pack(side='right')
        self.log_button=ttk.Button(line,style='Soft.TButton',command=self.toggle_log)
        self.log_button.pack(side='right',padx=(5,10))
        for name,cmd in [('환경 점검',app.do_doctor),('작업 폴더',app.open_workdir),
                         ('자산 폴더',app.open_assets),('데이터 설정',app.data_settings)]:
            button(line,name,cmd,'Action' if name=='데이터 설정' else 'Quiet')
        self.logbox=logs=ttk.Frame(box,padding=(20,0,20,12))
        logs.grid(row=2,column=0,sticky='ew')
        logs.columnconfigure(0,weight=1)
        app.text=t=tk.Text(logs,height=6,width=1,wrap='char',font=('맑은 고딕',-13),background='#152f39',
                            foreground='#daebed',insertbackground=PAPER,borderwidth=0,padx=10,pady=8)
        t.grid(row=0,column=0,sticky='ew')
        sc=ttk.Scrollbar(logs,command=t.yview)
        sc.grid(row=0,column=1,sticky='ns')
        t.configure(yscrollcommand=sc.set,state='disabled')
        t.tag_configure('bad',foreground='#ffb1a0')
        t.tag_configure('good',foreground=MINT)
        self.toggle_log()

    def toggle_log(self,show=None):
        if show is None:
            show=not bool(self.logbox.grid_info())
        if show:
            self.logbox.grid()
            self.app.text.see('end')
        else:
            self.logbox.grid_remove()
        self.log_button.configure(text='진행 기록  －' if show else '진행 기록  ＋')

    def working(self,on):
        self.stop.configure(state='normal' if on else 'disabled')
        if on:
            self.progress.grid()
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.grid_remove()
