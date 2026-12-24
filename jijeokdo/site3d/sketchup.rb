# frozen_string_literal: true
require 'digest'
require 'sketchup.rb'
require 'json'
require_relative 'grading'
require_relative 'bodies'
require_relative 'detail'
require_relative 'streets'
require_relative 'cost_render'
require_relative 'water_output'
require_relative 'glb_buildings'
require_relative 'landmarks'
require_relative 'facade'

module SitePlanSiteModel
  extend self
  DIR = File.expand_path(ENV.fetch('SITEPLAN_SITE_RUN'))
  MODEL = File.join(DIR, '대지모델.skp')
  TEMPLATE = File.join(DIR, 'source.skp')
  def point(p, lift = 0)
    Geom::Point3d.new(p[0].m, p[1].m, (p[2] + lift).m)
  end

  def group(parent, name)
    item = parent.add_group
    item.name = name
    item
  end

  # Site elements the user kept (elements.py). Older model.json files have none: build all.
  def want?(data, key)
    on = data['elements']
    on.nil? || on.include?(key)
  end

  def generate(model, data, plan={})
    raise '전용 템플릿 필요' unless File.identical?(model.path,TEMPLATE)
    model.start_operation('대지 현황', true)
    model.entities.clear!
    model.options['UnitsOptions']['LengthFormat'] = 0
    model.options['UnitsOptions']['LengthUnit'] = 4
    model.rendering_options['DisplayColorByLayer'] = false
    model.rendering_options['RenderMode'] = 2
    model.rendering_options['Texture'] = true
    model.rendering_options['DrawSilhouettes'] = false
    opts = model.rendering_options
    opts['EdgeDisplayMode'] = 0
    opts['AmbientOcclusion'] = true if opts.keys.include?('AmbientOcclusion')
    shadows = model.shadow_info
    shadows['Light'] = 63
    shadows['Dark'] = 32
    shadows['UseSunForAllShading'] = false
    shadows['DisplayOnGroundPlane'] = false
    shadows['DisplayShadows'] = true
    model.rendering_options['DrawGround'] = false
    model.rendering_options['DrawHorizon'] = false
    model.rendering_options['BackgroundColor'] = Sketchup::Color.new(255, 255, 255)
    model.set_attribute('siteplan','origin5186',data['origin'])
    model.set_attribute('siteplan','terrain',data['source'])
    model.set_attribute('siteplan','credit',File.read(File.join(DIR,'광역지형_출처.txt'),encoding:'bom|utf-8')) if data['regional']
    model.set_attribute('siteplan','address',data['address'])
    model.set_attribute('siteplan','cadOrigin5186',data['cadOrigin'])
    model.set_attribute('siteplan','autoElements',data['elements']) if ENV['SITEPLAN_AUTO_VERIFY'] == '1' && data['elements']
    model.set_attribute('siteplan','siteArea_m2',data['siteArea'])
    model.set_attribute('siteplan','radius_m',data['radius']) if data['radius']
    root = model.entities
    ground, parcels, roads, site, buildings = %w[01_현황지형 02_지적경계 03_도로경계 04_사업대지 05_주변건물].map do |name|
      obj = group(root,name)
      obj.layer = model.layers.add(name)
      obj
    end
    [parcels,roads].each { |obj| obj.layer.visible = false }
    ground.set_attribute('siteplan', 'supportId', 'ground') if data['supports']
    texture = SitePlanBodies.ground_material(model,data,File.join(DIR,'ground.png'))
    SitePlanBodies.generate(model,data,File.join(DIR,'civil_bodies.jsonl'),texture)
    data['parcels'].each do |pnu,road,ring|
      item = group((road ? roads : parcels).entities,pnu)
      item.entities.add_edges(ring.map { |p| point(p,0.08) })
    end
    data['site'].each_with_index do |ring,idx|
      outline = group(site.entities,format('대지경계 %02d',idx+1))
      outline.entities.add_edges(ring.map { |p| point(p) })

    end
    provenance = JSON.parse(File.read(File.join(DIR,'자료신뢰도.json'),encoding:'UTF-8')).fetch('buildings')
    originals = data['buildings'].each_with_index.map do |row,idx|
      if idx % 500 == 0
        Sketchup.status_text = "건물 생성 #{idx}/#{data['buildings'].size}"
      end
      item = group(buildings.entities,row['name'])
      provenance.fetch(idx).each { |k,v| item.set_attribute('siteplan',k,v) }
      row.each { |k,v| item.set_attribute('siteplan',k,v.is_a?(Hash) ? JSON.generate(v) : v) unless k == 'loops' }
      ents = item.entities
      rings = row['loops'].map { |loop| loop.map { |x,y| point([x,y,row['base']]) } }
      face = ents.add_face(rings.shift)
      face.reverse! if face.normal.z < 0
      rings.each { |hole| ents.add_face(hole).erase! }
      face = ents.grep(Sketchup::Face).max_by(&:area)
      face.pushpull(row['height'].m)
      item.material = row['target'] ? '#C3A078' : '#F4F3F1'
      ents.grep(Sketchup::Face).each do |f|
        f.material = row['target'] ? '#FFB769' : '#FFFFFF' if f.normal.z > 0.99
      end
      item
    end
    SitePlanGlbBuildings.generate(model,data['glbBuildings'],originals: originals,rows: data['buildings'])
    SitePlanLandmarks.generate(model,data,originals)
    SitePlanFacade.generate(model,data,originals,DIR) if data['facades']
    %w[06_등고선 07_표고점].each_with_index do |name,i|
      next if data['flat'] || !want?(data,'review')
      layer = model.layers.add(name)
      layer.visible = false
      obj = group(root,name)
      obj.layer = layer
      if i == 0
        data['contours'].each do |line|
          obj.entities.add_edges(line.map { |p| point(p) })
        end
      elsif i == 1
        data['spots'].each do |p|
          obj.entities.add_cpoint(point(p))
          obj.entities.add_text(format('EL %.2f',p[2]+data['origin'][2]),point(p),[0,0,1.m])
        end
      end
    end
    {'water'=>'09_하천망','parks'=>'10_공원녹지계획','plans'=>'11_계획도로','levee'=>'13_제방필지'}.each do |key,name|
      next unless want?(data,'review')
      obj = group(root,name)
      obj.layer = model.layers.add(name)
      obj.layer.visible = false
      data.fetch('linework',{}).fetch(key,[]).each do |line|
        pts = line.map { |p| point(p,0.12) }
        obj.entities.add_edges(pts) if pts.size >= 2
      end
    end
    SitePlanDetail.generate(model,data,plan)
    JijeokStreets.generate(model,data,plan)
    SitePlanWater.generate(model,data)
    view = model.active_view
    view.camera = Sketchup::Camera.new([105.m,-330.m,246.m],[0,0,12.m],[0,0,1],false)
    view.zoom_extents
    view.zoom(0.80)
    radius = data['radius'].to_f
    if radius >= 400
      view.camera.height = [view.camera.height,(radius * 2360.0 / 1500).m].max
    end
    model.commit_operation
    model.save(MODEL)
    raise '저장 실패' unless File.size?(MODEL) && !model.modified?
    verify(model,data,'built')
  rescue StandardError
    model.abort_operation
    raise
  end

  # Compare reopened placements to their source rows, independent of entity order.
  def verify_actual(groups, objects, data)
    street = data.fetch('streets')
    counts = {}
    %w[trees lights].each do |key|
      records = street.fetch("registered_#{key}", [])
      next if records.empty?
      prefix = key == 'trees' ? '26_' : '25_'
      root = groups.find { |g| g.name.start_with?(prefix) }
      instances = root.entities.grep(Sketchup::ComponentInstance).to_h do |inst|
        [inst.get_attribute('siteplan','costIndex'),inst]
      end
      records.each_with_index do |row, i|
        index = row.fetch('index', i)
        obj = instances.fetch(index)
        pos = street.fetch('furniture').fetch(key).fetch(index)
        raise '등록 위치 불일치' if obj.transformation.origin.distance(point(pos)).to_m > 0.0001
        fields = key == 'trees' ? %w[species sheet row] : %w[id source]
        if key == 'lights' && row['measureSource']
          fields += %w[measureDate measureSource]
          axis = obj.transformation.xaxis
          if (obj.bounds.depth.to_m - pos[4]).abs > 0.0001 ||
             (axis.x - Math.cos(pos[3].degrees)).abs > 0.000001 ||
             (axis.y - Math.sin(pos[3].degrees)).abs > 0.000001
            raise '등주 측정 높이·방향 불일치'
          end
          counts['measuredLights'] = counts.fetch('measuredLights',0) + 1
        end
        if key == 'trees' && row['heightM']
          fields += %w[sizeId sizeDate sizeSource]
          tr = obj.transformation
          extents = obj.definition.bounds
          width = tr.origin.distance(tr * Geom::Point3d.new(extents.width, 0, 0)).to_m
          depth = tr.origin.distance(tr * Geom::Point3d.new(0, extents.height, 0)).to_m
          unless (width - row['crownM']).abs < 0.0001 &&
                 (depth - row['crownM']).abs < 0.0001 &&
                 (obj.bounds.depth.to_m - row['heightM']).abs < 0.0001
            raise '가로수 측정 치수 불일치'
          end
          counts['sizes'] = counts.fetch('sizes',0) + 1
        end
        fields.each do |field|
          raise '등록 출처 불일치' unless obj.get_attribute('siteplan',field) == row.fetch(field)
        end
      end
      counts[key] = records.size
    end
    by_id = objects.group_by { |obj| obj.get_attribute('siteplan','id') }
    data['buildings'].each do |row|
      next unless row['heightSource'] || row['baseSource']
      matches = by_id.fetch(row['id'])
      raise '실제자료 건물 식별자 중복' unless matches.size == 1
      obj = matches.first
      %w[heightSource baseSource].each do |field|
        next unless row[field]
        raise '건물 출처 불일치' unless obj.get_attribute('siteplan',field) == row[field]
        counts[field] = counts.fetch(field,0) + 1
      end
      raise '건물 높이 불일치' if (obj.bounds.depth.to_m-row['height']).abs > 0.0001
      raise '기단 표고 불일치' if (obj.bounds.min.z.to_m-row['base']).abs > 0.0001
    end
    counts
  end

  def verify(model,data,stage)
    groups = model.entities.grep(Sketchup::Group).sort_by(&:name)
    # SketchUp discards empty groups at commit, e.g. for river-only parcels.
    buildings = groups.find { |g| g.name == '05_주변건물' }
    raise '주변 건물 그룹 누락' if buildings.nil? && !data.fetch('buildings').empty?
    objects = buildings ? buildings.entities.grep(Sketchup::Group) : []
    target = objects.find { |g| g.get_attribute('siteplan','target') }
    ground = groups.find { |g| g.name=='01_현황지형' }
    civil,max_uv,texture = SitePlanBodies.verify(model,data)
    heights = objects.map { |g| (g.bounds.depth.to_m-g.get_attribute('siteplan','height')).abs }
    walls = objects.flat_map { |o| o.entities.grep(Sketchup::Face) }.select { |f| f.material&.name&.start_with?('추정입면_') }
    roofs = objects.count { |o| o.entities.grep(Sketchup::Face).any? { |f| f.normal.z > 0.99 && (o.bounds.max.z-f.bounds.max.z).to_m > 0.5 } }
    extraction = groups.find { |g| g.name == '08_사업지형_추출용' }
    projected = extraction.entities.grep(Sketchup::Group).sum do |part|
      tr = part.transformation
      part.entities.grep(Sketchup::Face).sum { |f| f.normal.z>0 ? f.area(tr)*f.normal.z : 0.0 }
    end * 0.0254**2
    raise '추출한 사업지형 면적 오류' if (projected-data['siteArea']).abs > 0.01
    radius = data['radius'].to_f
    report = {radius_m: radius, site_area_m2: projected, walls: walls.length, roofs: roofs, address: data['address'], version: Sketchup.version, stage: stage, groups: groups.map(&:name),
              buildings: objects.size, solid: objects.count(&:manifold?), target: target&.name,
              height: target && target.bounds.depth.to_m, max_height_error_m: heights.max.to_f,
              triangles: data['triangles'].size, civil: civil, uv_error_px: max_uv, texture: texture ? texture.texture.image_width : 0,
              origin: model.get_attribute('siteplan','origin5186'), streets: JijeokStreets.faces(model)}
    if civil[:terrainTexture]
      report[:scene_mode] = data['scene_mode']
      report[:terrainTexture] = civil[:terrainTexture]
    end
    report[:water] = SitePlanWater.verify(model, data) if data['hydro']
    report[:supports] = verify_supports(model, data) if data['supports']
    glb = SitePlanGlbBuildings.verify(model,data['glbBuildings'],originals: objects,rows: data['buildings'])
    report[:glbBuildings] = glb if glb
    report[:landmarks] = SitePlanLandmarks.verify(model,data,objects) if data['landmarks'] && !data['landmarks'].empty?
    report[:facades] = SitePlanFacade.verify(model,data,objects) if data['facades']
    report[:cityLod] = SitePlanForest.verify(model,data) if data.dig('cityDetail','enabled')
    report[:actualSources] = verify_actual(groups,objects,data) if data['realSources']
    report[:costGeometry] = SitePlanCost.count(model) if ENV['SITEPLAN_COST_VERIFY']=='1'
    if ENV['SITEPLAN_AUTO_VERIFY'] == '1'
      report[:autoGeometry] = {units: model.options['UnitsOptions']['LengthUnit'],
                               cadOrigin: model.get_attribute('siteplan','cadOrigin5186'),
                               elements: model.get_attribute('siteplan','autoElements'),
                               visibility: model.layers.map { |tag| [tag.name,tag.visible?] }.sort,
                               paint: JijeokStreets.paint_signature(model)}
    end
    File.write(File.join(DIR,stage+'.json'),JSON.pretty_generate(report))
    model.active_view.write_image(filename: File.join(DIR,stage+'.png'),width: 1500,height: 1050,antialias: true)
    raise '검증 실패' unless objects.size == data['buildings'].size && heights.max.to_f < 0.001 &&
      walls.empty? && roofs.zero? &&
      max_uv < 0.5 && report[:solid] == objects.size
    street = data['streets']
    if data['scene_mode'] == 'projection'
      SitePlanBodies.check_projected_streets(civil[:counts],report[:streets])
    elsif street
      raise '도로 보도·노면표시 생성 실패' if (%w[walk_rule walk_hd walk_edge].any? { |k| !street.fetch(k, []).empty? } != (report[:streets]['22'] > 0)) ||
        (%w[mark_rule mark_hd].any? { |k| street[k].values.any? { |v| !v.empty? } } != (report[:streets]['23'] > 0))
    end
    if street
      furniture = street['furniture']
      raise '가로등 생성 실패' unless furniture.fetch('lights',[]).size == report[:streets]['25']
      raise '가로수 생성 실패' unless furniture.fetch('trees',[]).size == report[:streets]['26']
    end
    if stage == 'reopened'
      view = model.active_view
      view.write_image(filename: File.join(DIR,'조감_전체.png'),width:2400,height:1600,antialias:true)
      if radius >= 400
        original_height = view.camera.height
        begin
          view.zoom(1.97)
          view.write_image(filename: File.join(DIR,'조감_근경.png'),width:2200,height:1350,antialias:true)
        ensure
          view.camera.height = original_height
        end
      end
    end
    if stage == 'reopened' && !data['flat'] && !data['regional']
      level = SitePlanGrade.balance(data)
      initial = SitePlanGrade.volumes(data['grading']['inside'],level-data['origin'][2])
      raised = SitePlanGrade.volumes(data['grading']['inside'],level-data['origin'][2]+1.0)
      delta = raised[1]-raised[0]-initial[1]+initial[0]
      raise '계획고 변경 부피 검사 실패' if (delta-data['siteArea']).abs > 0.01
      results = {level:level,initial:initial,raised:raised,delta:delta}
      if data['detail']
        view.camera = Sketchup::Camera.new([50.m,-110.m,250.m],[0,0,0],[0,0,1],false)
        view.camera.height = [Math.sqrt(data['siteArea'])*2.8,140].max.m
        view.write_image(filename:File.join(DIR,'사업지_현황.png'),width:1800,height:1350,antialias:true)
        modes = [['수직옹벽',false]]
        modes << ['사면',true] if data['grading']['transition']
        modes.each do |label,slope|
          result = SitePlanGrade.apply(model,data,level,slope)
          raise '현황 전환 실패' unless ground.hidden?
          raise '대상 건물 숨김 실패' if target && !target.hidden?
          results[label] = result
          current = model.entities.grep(Sketchup::Group).find { |g| g.get_attribute('siteplan','plan') }
          pads = current.entities.grep(Sketchup::Group).select { |g| g.name.start_with?('계획 평탄면') }
          results[label+'_입체'] = !pads.empty? && pads.all?(&:manifold?)
          results[label+'_경계'] = SitePlanGrade.summary(data,level) if label == '수직옹벽'
          if label == '수직옹벽' && data['grading']['wall']
            plan = model.entities.grep(Sketchup::Group).find { |g| g.get_attribute('siteplan','plan') }
            wall = plan.entities.grep(Sketchup::Group).find { |g| g.name.start_with?('계획 옹벽') }
            raise '옹벽 생성 실패' unless wall && wall.entities.grep(Sketchup::Face).size > 0
            rel = level-data['origin'][2]
            tallest = data['grading']['wall']['sides'].flatten(1).map { |p| (rel-p[2]).abs }.max
            results['옹벽'] = {faces: wall.entities.grep(Sketchup::Face).size, solid: wall.manifold?,
                              height_max_m: tallest.round(3), span_m: wall.bounds.depth.to_m.round(3)}
          end
          view.write_image(filename:File.join(DIR,"계획_#{label}.png"),width:1800,height:1350,antialias:true)
          dest = File.join(DIR,"계획_#{label}.skp")
          model.save(dest)
          raise '계획 저장 실패' unless File.size?(dest) && !model.modified?
        end
        model.start_operation('현황 전환 검증',true)
        SitePlanGrade.show(model,false)
        raise '현황 복원 실패' if ground.hidden? || target&.hidden?
        model.abort_operation
      end
      File.write(File.join(DIR,'grade.json'),JSON.pretty_generate(results))
    end
    File.write(File.join(DIR,stage+'.pass'),Time.now.to_s)
  end

  def verify_supports(model, data)
    roots = model.entities.grep(Sketchup::Group)
    deck = roots.find { |group| group.name.start_with?('14_') }
    expected = want?(data, 'decks') ? data.dig('detail', 'deck_sources').to_a.map { |r| r['id'] }.uniq : []
    actual = deck ? deck.entities.grep(Sketchup::Group).map { |g| g.get_attribute('siteplan','supportId') }.compact.uniq : []
    raise '고가·교량 상판 지지면 ID 불일치' unless expected.sort == actual.sort
    lower = roots.find { |group| group.name.start_with?('27_') }
    expected_lower = want?(data,'underpass') ? data.fetch('underpasses', []).map { |row| row['supportId'] }.compact.uniq : []
    actual_lower = lower ? lower.entities.grep(Sketchup::Group).map { |g| g.get_attribute('siteplan','supportId') }.compact.uniq : []
    raise '지하차도 지지면 ID 불일치' unless expected_lower.sort == actual_lower.sort
    {deck: actual.sort, underpass: actual_lower.sort}
  end

  UI.start_timer(1,false) do
    begin
      data = JSON.parse(File.read(File.join(DIR,'model.json'),encoding:'UTF-8'))
      plan_path = File.join(DIR,'cost_plan.json')
      plan = File.file?(plan_path) ? JSON.parse(File.read(plan_path,encoding:'UTF-8')) : {}
      model = Sketchup.active_model
      if !model.path.empty? && File.exist?(TEMPLATE) && File.identical?(model.path,TEMPLATE)
        raise '새 결과 폴더가 필요합니다' if File.exist?(MODEL)
        generate(model,data,plan)
      elsif !model.path.empty? && File.dirname(model.path.tr('\\','/')) == DIR &&
            File.basename(model.path) == 'verify.skp' && model.get_attribute('siteplan','origin5186')
        verify(model,data,'reopened')
      end
      UI.start_timer(1,false) { Sketchup.quit if Sketchup.active_model == model && !model.modified? }
    rescue Exception => e
      File.write(File.join(DIR,'error.log'),[e.message,*e.backtrace].join("\n"))
    end
  end
end
