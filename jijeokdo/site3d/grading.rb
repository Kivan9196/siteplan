# frozen_string_literal: true
require_relative 'face_builder'
module SitePlanGrade
  extend self

  # Integral of the positive portion of a linear depth over a triangle.
  def positive(area, heights)
    a,b,c = heights.sort
    return 0.0 if c <= 0
    mean = area*(a+b+c)/3.0
    return mean if a >= 0
    return area*c**3/(3.0*(c-a)*(c-b)) if b <= 0
    mean + area*(-a)**3/(3.0*(b-a)*(c-a))
  end

  def volumes(tris, level)
    cut = fill = 0.0
    tris.each do |tri|
      a,b,c = tri
      area = ((b[0]-a[0])*(c[1]-a[1])-(c[0]-a[0])*(b[1]-a[1])).abs/2.0
      depths = tri.map { |p| level - p[2] }
      fill += positive(area,depths)
      cut += positive(area,depths.map { |d| -d })
    end
    [cut,fill]
  end

  def surface(group, triangles, level = nil, texture = nil)
    SitePlanFaces.build(group.entities) do |builder|
      triangles.each do |tri|
        points = tri.map { |x,y,z| Geom::Point3d.new(x.m,y.m,(level || z).m) }
        next if points.uniq.length < 3 || points.combination(2).any? { |a,b| a.distance(b) < 0.00003.m }
        normal = (points[1]-points[0]).cross(points[2]-points[0])
        next if normal.length < 0.0001.m * points.combination(2).map { |u,v| u.distance(v) }.max.to_f
        face = builder.add_face(points)
        next unless face
        face.reverse! if face.normal.z < 0
        if texture && tri.first.size >= 5
          pairs = points.zip(tri).flat_map { |v,p| [v,Geom::Point3d.new(p[3],1-p[4],1)] }
          face.position_material(texture,pairs,true)
        end
        face.edges.each { |e| e.hidden = true if e.faces.length == 2 }
      end
    end

    group.material = level ? '#efd1a1' : '#c8d2c9'
  end

  # Close only exposed edges. Cut/fill and the plan area use the original top.
  def close_pad(pad)
    lift = Geom::Vector3d.new(0,0,-0.30.m)
    loops = pad.entities.grep(Sketchup::Face).map { |f| f.outer_loop.vertices.map(&:position) }
    boundary = pad.entities.grep(Sketchup::Edge).filter_map do |edge|
      next unless edge.faces.size==1
      a,b = edge.start.position,edge.end.position
      a,b = b,a if edge.reversed_in?(edge.faces.first)
      [a,a+lift,b+lift,b]
    end
    SitePlanFaces.build(pad.entities) do |builder|
      loops.each do |row|
        face = builder.add_face(row.reverse.map { |p| p+lift })
        face.reverse! if face.normal.z>0
      end
      boundary.each { |row| builder.add_face(row) }
    end
    pad.set_attribute('siteplan','sectionM',0.30)
    pad.entities.grep(Sketchup::Edge).each { |e| e.hidden=true if e.faces.size==2 && e.faces.first.normal.dot(e.faces.last.normal)>0.9999 }
  end

  def close_edges(plan, triangles, level)
    boundary = {}
    triangles.each do |tri|
      tri.each_with_index do |a,i|
        b = tri[(i+1)%3]
        key = [a,b].map { |v| v.first(2).map { |n| n.round(6) } }.sort
        boundary[key] = [a,b] unless boundary.delete(key)
      end
    end
    sides = plan.entities.add_group
    sides.name = '계획 경계 수직 단차'
    sides.material = '#b2a99b'
    boundary.each_value do |a,b|
      next if Math.hypot(a[0]-b[0],a[1]-b[1]) < 0.0001
      section = [a]
      if (a[2]-level)*(b[2]-level) < 0
        t = (level-a[2])/(b[2]-a[2])
        section << [a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1]),level]
      end
      section << b
      section.each_cons(2) do |p,q|
        points = [p,q,[q[0],q[1],level],[p[0],p[1],level]].map do |x,y,z|
          Geom::Point3d.new(x.m,y.m,z.m)
        end
        points = points.each_with_object([]) { |v,list| list << v unless list.include?(v) }
        next if points.size<3 || points[0].vector_to(points[1]).cross(points[0].vector_to(points[2])).length < 0.0001
        next if points.combination(2).any? { |u,v| u.distance(v)<0.0001.m }
        part = sides.entities.add_group
        face = part.entities.add_face(points)
        face.pushpull(0.15.m) if face
      end
    end
  end

  # Same bands as grading.py BANDS. Review classes only, not a structural design.
  BANDS = [[0.3,'경미'],[1.0,'낮은 단차'],[2.0,'옹벽 검토'],[Float::INFINITY,'높은 옹벽·안전시설 검토']].freeze

  def band(dh)
    BANDS.find { |limit,_| dh.abs <= limit }.last
  end

  def ring_area(wall)
    wall['tris'].sum do |a,b,c|
      ((b[0]-a[0])*(c[1]-a[1])-(c[0]-a[0])*(b[1]-a[1])).abs/2.0
    end
  end

  # Solid wall ring: top at max(plan, neighbour ground), base at min(...).
  def build_wall(plan, wall, level)
    group = plan.entities.add_group
    group.name = format('계획 옹벽 두께 %.2fm (검토용)',wall['thickness'])
    group.material = '#b9b4ab'
    top = ->(p) { [p[0],p[1],[level,p[2]].max] }
    base = ->(p) { [p[0],p[1],[level,p[2]].min-0.10] }
    loops = []
    wall['tris'].each { |tri| loops << tri.map(&top) << tri.map(&base).reverse }
    wall['sides'].each { |a,b| loops << [base.(a),base.(b),top.(b),top.(a)] }
    SitePlanFaces.build(group.entities) do |builder|
      loops.each do |loop|
        points = loop.map { |x,y,z| Geom::Point3d.new(x.m,y.m,z.m) }
        points = points.each_with_object([]) { |v,list| list << v unless list.any? { |u| u.distance(v) < 0.0002.m } }
        next if points.size < 3
        normal = (points[1]-points[0]).cross(points[2]-points[0])
        next if normal.length < 0.000001.m
        begin
          builder.add_face(points)
        rescue ArgumentError
          next
        end
      end
    end
    group
  end

  # Boundary length per review band for a plan level (absolute EL).
  def summary(data, absolute)
    level = absolute - data['origin'][2]
    rows = Hash.new { |h,k| h[k] = 0.0 }
    road = []
    data['grading'].fetch('edges',[]).each do |_,_,_,_,length,ground,kind,_|
      dh = level - ground
      rows[band(dh)] += length
      road << dh if %w[도로 차도 보도 자전거도로].include?(kind)
    end
    {bands: BANDS.map { |_,label| [label,rows[label].round(1)] },
     road_max: road.empty? ? nil : road.max_by(&:abs).round(2),
     road_length: data['grading'].fetch('edges',[]).sum { |e| %w[도로 차도 보도 자전거도로].include?(e[6]) ? e[4] : 0 }.round(1)}
  end

  def balance(data)
    tris = data['grading']['inside']
    area = data['grading']['area']
    cut,fill = volumes(tris,0.0)
    data['origin'][2] + (cut-fill)/area
  end

  def apply(model, data, absolute, slope=false)
    grade = data.fetch('grading')
    level = absolute - data['origin'][2]
    raise '계획고를 확인하세요' unless level.finite?
    raise '3m 사면을 적용할 내부 면적이 없습니다' if slope && !grade['transition']
    tris = slope ? grade['transition'] : grade['inside']
    delta = tris.map { |tri| tri.map { |x,y,z,w| [x,y,(level-z)*(w || 1.0)] } }
    fill,cut = volumes(delta,0.0)
    model.start_operation('계획고 변경',true)
    old = model.entities.grep(Sketchup::Group).find { |g| g.get_attribute('siteplan','plan') }
    old.erase! if old
    plan = model.entities.add_group
    plan.name = format('06_계획대지 EL %.2fm · 절토 %.1f 성토 %.1f m³',absolute,cut,fill)
    plan.set_attribute('siteplan','plan',true)
    plan.set_attribute('siteplan','level_m',absolute)
    plan.set_attribute('siteplan','cut_m3',cut)
    plan.set_attribute('siteplan','fill_m3',fill)
    plan.set_attribute('siteplan','slope',slope)
    outer = model.entities.grep(Sketchup::Group).find { |g| g.get_attribute('siteplan','outer') }
    unless outer || model.get_attribute('siteplan','splitGround')
      outer = model.entities.add_group
      outer.name = '12_계획용 주변 현황'
      outer.set_attribute('siteplan','outer',true)
      tex = model.materials['필지도로_자체지도']
      grade['outside'].each_slice(1800) { |slice| surface(outer.entities.add_group,slice,nil,tex) }
    end
    pad = plan.entities.add_group
    pad.name = '계획 평탄면'
    if slope
      pad.name = '계획 평탄면 및 경계 안쪽 3m 사면'
      mesh = tris.map { |tri| tri.map { |x,y,z,w| [x,y,z+(level-z)*w] } }
      surface(pad,mesh)
      pad.entities.grep(Sketchup::Face).each { |f| f.material = f.normal.z > 0.999999 ? '#efd1a1' : '#98ad78' }
    elsif grade['wall']
      wall = grade['wall']
      pad.name = '계획 평탄면 (옹벽 안쪽)'
      surface(pad,wall['pad'],level)
      build_wall(plan,wall,level)
    else
      surface(pad,tris,level)
      close_edges(plan,tris,level)
    end
    area = pad.entities.grep(Sketchup::Face).sum { |f| f.area*f.normal.z.abs } * 0.0254**2
    if !slope && grade['wall']
      raise '옹벽 안쪽 평탄면 면적 불일치' if (area - grade['wall']['core_area']).abs > 0.01
      area += ring_area(grade['wall'])
    end
    raise '계획면 면적 불일치' if (area - grade['area']).abs > 0.01
    close_pad(pad)
    show(model,true)
    model.commit_operation
    [cut,fill,area]
  rescue StandardError
    model.abort_operation if defined?(plan) && plan
    raise
  end

  def show(model, planned)
    model.entities.grep(Sketchup::Group).each do |group|
      if group.get_attribute('siteplan','plan') || group.get_attribute('siteplan','outer')
        group.hidden = !planned
      elsif %w[01_현황지형 04_사업대지].include?(group.name)
        group.hidden = planned
      elsif group.name == '05_주변건물'
        group.entities.grep(Sketchup::Group).each do |item|
          item.hidden = planned if item.get_attribute('siteplan','target')
        end
      end
    end
    model.active_view.invalidate
  end

  def live_dialog(model,data)
    existing = model.entities.grep(Sketchup::Group).find { |g| g.get_attribute('siteplan','plan') }
    initial = existing ? existing.get_attribute('siteplan','level_m') : balance(data).round(3)
    slope_ok = !data['grading']['transition'].nil?
    dialog = UI::HtmlDialog.new(dialog_title:'지적도 및 대지 생성  |  계획고 · 절성토',preferences_key:'siteplan_jijeokdo_grade',
                                width:420,height:520,resizable:true,style:UI::HtmlDialog::STYLE_UTILITY)
    dialog.set_html(LIVE_HTML.sub('__INITIAL__',format('%.3f',initial)).gsub('__BALANCE__',format('%.3f',balance(data)))
                              .sub('__SLOPE__',slope_ok ? '' : 'disabled'))
    dialog.add_action_callback('apply') do |_,level,mode|
      begin
        raise '모델이 닫혔습니다' unless model.valid? && Sketchup.active_model == model
        slope = mode == 'slope'
        cut,fill,area = apply(model,data,level.to_f,slope)
        info = summary(data,level.to_f)
        dialog.execute_script("show(#{JSON.generate(cut:cut.round(1),fill:fill.round(1),area:area.round(2),
                              bands:info[:bands],road_max:info[:road_max],road_length:info[:road_length])})")
      rescue StandardError => e
        dialog.execute_script("fail(#{JSON.generate(e.message)})")
      end
    end
    dialog.show
  end

  LIVE_HTML = <<~HTML
    <!doctype html><html><head><meta charset="utf-8"><style>
    body{font:13px 'Malgun Gothic',sans-serif;margin:14px;color:#222}
    input[type=number]{width:110px;font-size:15px}button{margin:2px;padding:3px 8px}
    table{border-collapse:collapse;width:100%;margin-top:8px}td{padding:3px 4px;border-bottom:1px solid #ddd}
    td.n{text-align:right}.err{color:#b00}.note{color:#666;font-size:11px;margin-top:10px}
    </style></head><body>
    <div>계획 표고 EL <input id="lv" type="number" step="0.01" value="__INITIAL__"> m</div>
    <div><button data-d="-0.5">-0.5</button><button data-d="-0.1">-0.1</button>
    <button data-d="0.1">+0.1</button><button data-d="0.5">+0.5</button>
    <button id="bal">균형고 __BALANCE__</button></div>
    <div><label><input type="radio" name="m" value="wall" checked> 옹벽(두께 0.3m)</label>
    <label><input type="radio" name="m" value="slope" __SLOPE__> 안쪽 3m 사면</label></div>
    <table id="out"><tr><td>계산 중</td></tr></table>
    <div id="msg" class="err"></div>
    <div class="note">값을 바꾸면 0.4초 뒤 계획 그룹을 다시 만듭니다. 보간 지형에 따른 개략값이며 경계 높이차 구분은 검토용입니다. 구조 설계가 아닙니다.</div>
    <script>
    var t=null,lv=document.getElementById('lv');
    function mode(){return document.querySelector('input[name=m]:checked').value}
    function run(){clearTimeout(t);t=setTimeout(function(){sketchup.apply(lv.value,mode())},400)}
    lv.addEventListener('input',run);
    document.querySelectorAll('input[name=m]').forEach(function(r){r.addEventListener('change',run)});
    document.querySelectorAll('button[data-d]').forEach(function(b){b.onclick=function(){
      lv.value=(parseFloat(lv.value)+parseFloat(b.dataset.d)).toFixed(2);run()}});
    document.getElementById('bal').onclick=function(){lv.value='__BALANCE__';run()};
    function show(r){document.getElementById('msg').textContent='';
      var h='<tr><td>절토</td><td class=n>'+r.cut+' m³</td></tr><tr><td>성토</td><td class=n>'+r.fill+' m³</td></tr>'+
      '<tr><td>수평면적</td><td class=n>'+r.area+' m²</td></tr>';
      r.bands.forEach(function(b){h+='<tr><td>경계 '+b[0]+'</td><td class=n>'+b[1]+' m</td></tr>'});
      if(r.road_max!==null)h+='<tr><td>도로 접속 최대 높이차 (접도 '+r.road_length+' m)</td><td class=n>'+r.road_max+' m</td></tr>';
      document.getElementById('out').innerHTML=h}
    function fail(m){document.getElementById('msg').textContent=m}
    run();
    </script></body></html>
  HTML

  def menu(model,folder)
    data = JSON.parse(File.read(File.join(folder,'model.json'),encoding:'UTF-8'))
    return if data['flat'] || data['regional']
    menu = UI.menu('Plugins').add_submenu('지적도 및 대지 생성  |  대지 계획')
    menu.add_item('계획고 입력 · 절성토 계산') do
      next unless model.valid? && Sketchup.active_model == model
      existing = model.entities.grep(Sketchup::Group).find { |g| g.get_attribute('siteplan','plan') }
      initial = existing ? existing.get_attribute('siteplan','level_m') : balance(data).round(3)
      types = data['grading']['transition'] ? '수직 옹벽|안쪽 3m 사면' : '수직 옹벽'
      input = UI.inputbox(['계획 표고 (m)','경계 처리'],[initial,'수직 옹벽'],['',types],'초기값은 수직 경계 절성토 균형고')
      next unless input
      begin
        cut,fill,area = apply(model,data,input.first,input.last == '안쪽 3m 사면')
        UI.messagebox(format("면적 %.2f m²\n절토 %.1f m³\n성토 %.1f m³\n보간 지형에 따른 개략값 · 선택한 경계 처리 반영",area,cut,fill))
      rescue StandardError => e
        UI.messagebox(e.message)
      end
    end
    menu.add_item('계획고 · 절성토 실시간 창') do
      next unless model.valid? && Sketchup.active_model == model
      live_dialog(model,data)
    end
    menu.add_item('현황 ↔ 계획') do
      next unless model.valid? && Sketchup.active_model == model
      plan = model.entities.grep(Sketchup::Group).find { |g| g.get_attribute('siteplan','plan') }
      if plan
        model.start_operation('현황·계획 전환',true)
        show(model,plan.hidden?)
        model.commit_operation
      else
        UI.messagebox('먼저 계획고를 입력하세요.')
      end
    end
  end
end
