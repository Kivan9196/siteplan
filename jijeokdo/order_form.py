"""Opt-in, online NGII topographic sheets only. Use the site's own form and button."""
import hashlib
import json

# The portal fills in the second select asynchronously, after setting the category.
PURPOSES = {
    '행위허가': ('지형·지물 등의 위치확인','상권·대지·환경 등 공간분석','교육시설 사전 조사'),
    '도시계획': ('토목·건축·하천 등 설계','국토·도시·지역 등 계획 수립 및 평가','도로 및 교통 활용','설계 및 공사 활용'),
    '제작 및 활용': ('융·복합 등을 통한 주제도 제작','내비·인터넷 등 지도서비스','응용시스템 및 플랫폼 구축',
                 '공간정보 분석 활용','측량 및 지도 제작','교육, 학술, 연구','콘텐츠 제작'),
    '행정 및 소송': ('민원 및 소송','행정업무'),
}
OPTIONS = tuple(v for group in PURPOSES.values() for v in group)
ORIGIN = 'https://map.ngii.go.kr'
TERMS = """root=>{
 const a=root.querySelector('article input[type=radio]#agree[name=onChkAgree]')?.closest('article');
 if(!a || a.querySelectorAll('p.article.box').length!==1 ||
    root.querySelectorAll('input[type=radio],input[type=checkbox]').length!==2 ||
    !a.querySelector('#disagree[name=onChkAgree]') ||
    a.querySelector('#agree').closest('label')?.textContent.trim()!=='동의합니다.')return '';
 return a.querySelector('p.article.box').textContent.trim().replace(/\\s+/g,' ');
}"""


def digest(text):
    return hashlib.sha256(text.encode('utf8')).hexdigest() if text else ''


def current_terms():
    from . import ngii
    try:
        if not ngii.logged_in():
            raise ValueError
        tab = ngii._tab()
        try:
            result = tab.js("""(async()=>{
              if(location.origin!=='https://map.ngii.go.kr')return '';
              const resp=await fetch('/pd/shbtManage/dowloadRequestForm.do',{
                method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded',
                'X-Requested-With':'XMLHttpRequest'},body:'mapType=1&orderGb=online&dType='});
              if(!resp.ok || resp.redirected)return '';
              const doc=new DOMParser().parseFromString(await resp.text(),'text/html');
              return ("""+TERMS+""")(doc);
            })()""")
        finally:
            tab.ws.close()
        if not result or '준수' not in result or len(result)>1800:
            raise ValueError
        return result
    except ngii.PlatformOffline:
        raise ValueError('국토정보플랫폼 점검 중입니다. 자동 신청은 점검 후에 설정하세요.') from None
    except Exception:
        raise ValueError('신청서 준수사항을 확인할 수 없습니다. 전용 창에서 로그인한 후 다시 저장하세요.') from None


def _birth_values(birth):
    """Only permit the saved value and the exact datepicker rendering of it."""
    if not isinstance(birth,str) or not birth.isascii() or not birth.isdecimal() or len(birth)!=8:
        raise ValueError('생년월일 저장 형식을 확인하세요.')
    return [birth, f'{birth[:4]}-{birth[4:6]}-{birth[6:]}']


def fill(tab,form):
    """Resolve both levels by exact label. Do not proceed on an ambiguous selection."""
    category = next((k for k,v in PURPOSES.items() if form['purpose'] in v),'')
    params = json.dumps([_birth_values(form['brthdy']),category,form['purpose']])
    notice_js=TERMS if form.get('notice') else "root=>'filled'"
    # Avoid emitting browser exceptions, which can contain submitted values.
    return tab.js("""(async ([dates,category,purpose])=>{
        const valid=()=>location.origin==='https://map.ngii.go.kr' &&
            location.pathname==='/pd/ctlsSvc/ctlsSvc.do' && !window.__kv?.done;
        const wait=()=>new Promise(resolve=>setTimeout(resolve,150));
        let root;
        for(let i=0;i<80 && valid();i++){
            root=document.querySelector('#modalPopup.mapApplication.online');
            if(root?.querySelector('input[name=onBrthdy]') && root.offsetWidth)break;
            await wait();
        }
        if(!valid()||!root?.offsetWidth||window.__kv?.manual)return 'manual';
        const b=root.querySelector('input[name=onBrthdy]'), t=root.querySelector('#onPurchsTitle'),
              p=root.querySelector('#onPurchsPurps');
        if(!b||!p||!t||b.disabled||b.readOnly||b.value && !dates.includes(b.value))return 'manual';
        const choose=(s,label)=>[...s.options].filter(o=>!o.disabled && o.value && o.text.trim()===label);
        const set=(s,v)=>{s.value=v;s.dispatchEvent(new Event('change',{bubbles:true}));};
        if(category){
            const groups=choose(t,category);
            if(groups.length!==1)return 'manual';
            if(t.value!==groups[0].value)set(t,groups[0].value);
        }
        for(let i=0;i<50 && !choose(p,purpose).length && valid() && root.isConnected;i++)await wait();
        const opts=choose(p,purpose);
        if(!valid() || window.__kv?.manual || !root.isConnected || opts.length!==1 || p.disabled ||
            (category && t.selectedOptions[0]?.text.trim()!==category))return 'manual';
        set(p,opts[0].value);
        if(b.value && !dates.includes(b.value))return 'manual';
        if(!b.value)set(b,dates[0]);
        if(!category || p.value!==opts[0].value || !dates.includes(b.value))return 'manual';
        return ("""+notice_js+""")(root) || 'manual';
    })("""+params+")")


def submit(tab,form,text):
    """One click in this session's original online modal. Never retry an uncertain order."""
    if not text or text=='manual' or digest(text)!=form.get('notice'):
        return False
    category = next((k for k,v in PURPOSES.items() if form['purpose'] in v),'')
    if not category:
        return False
    params = json.dumps([_birth_values(form['brthdy']),category,form['purpose'],text])
    return tab.js("""(([dates,category,purpose,terms])=>{
        const kv=window.__kv;
        if(location.origin!=='https://map.ngii.go.kr'||location.pathname!=='/pd/ctlsSvc/ctlsSvc.do'||
            !kv?.topo || kv.done || kv.sent || kv.msg || kv.manual)return false;
        const root=document.querySelector('#modalPopup.mapApplication.online');
        if(!root?.offsetWidth || document.querySelectorAll('[name=onBrthdy]').length!==1 ||
           !dates.includes(root.querySelector('[name=onBrthdy]').value) ||
           root.querySelector('#onPurchsTitle')?.selectedOptions[0]?.text.trim()!==category ||
           root.querySelector('#onPurchsPurps')?.selectedOptions[0]?.text.trim()!==purpose ||
           !root.querySelector('#onPurchsPurps').value || root.querySelector(':invalid') ||
           root.querySelector('input#disagree:checked') || ("""+TERMS+""")(root)!==terms)return false;
        const agree=root.querySelector('input[type=radio]#agree[name=onChkAgree]');
        const buttons=[...root.querySelectorAll('button')].filter(e=>e.innerText.trim()==='다운로드' &&
                  e.offsetWidth && !e.disabled);
        if(!agree || agree.disabled || buttons.length!==1)return false;
        agree.click();
        if(!agree.checked || !root.isConnected || kv.sent || kv.manual || kv.done)return false;
        kv.sent=true;
        buttons[0].click();
        return true;
    })("""+params+")") is True


def apply(tab,form,log):
    try:
        text=fill(tab,form)
    except Exception:
        text=None
    if not text or text=='manual':
        log('  신청서 입력값과 사용 목적을 사이트에서 직접 확인하세요.')
        return False
    if form.get('notice'):
        try:
            sent=submit(tab,form,text)
        except Exception:
            log('  신청 상태 확인 필요 · 신청내역을 확인하세요.')
            return True  # uncertain result, do not repeat
        if sent:
            log('  승인한 준수사항 일치 · 수치지도 다운로드 요청 전송')
            return True
        log('  자동 신청 보류 · 준수사항, 신청서 또는 입력값 변경을 확인하세요.')
    log('  자동 입력 완료 · 국토정보플랫폼에서 검토·동의 후 다운로드를 눌러 주세요.')
    return False
