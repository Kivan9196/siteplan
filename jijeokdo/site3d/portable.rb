require 'sketchup.rb'
require 'json'

require_relative 'face_builder'
module SitePlanPortable
  DIR = ENV.fetch('SITEPLAN_EXPORT')
  def self.run(model,stage)
    data = JSON.parse(File.binread(File.join(ENV.fetch('SITEPLAN_SITE_RUN'),'model.json')))
    nodes = data.fetch('nodes')
    index = nodes.each_with_index.to_h { |p,i| [p.first(2),i] }
    group = model.entities.grep(Sketchup::Group).find { |g| g.name == '01_현황지형' }
    split = model.get_attribute('siteplan','splitGround')
    if split
      transforms = {}
      faces = []
      model.entities.grep(Sketchup::Group).each do |root|
        next unless %w[01_현황지형 01_도로 01_블록 01_녹지].include?(root.name)
        root.entities.grep(Sketchup::Group).each do |part|
          next unless part.get_attribute('siteplan','topFaces')
          tops = part.entities.grep(Sketchup::Face).select { |f| f.get_attribute('siteplan','tin') }
          raise '지형 변경 감지' unless part.manifold? && tops.size==part.get_attribute('siteplan','topFaces')
          tr = part.transformation
          tops.each { |f| transforms[f.entityID] = tr }
          faces.concat(tops)
        end
      end
      raise '지형 윗면이 없습니다' if faces.empty?
    else
      faces = group.entities.grep(Sketchup::Face)
      if faces.empty?
        faces = group.entities.grep(Sketchup::Group).flat_map { |g| g.entities.grep(Sketchup::Face) }
      end
      raise '지형 변경 감지' unless faces.size == data['triangles'].size
    end
    if stage == 'source'
      model.start_operation('정사영상 내장',true)
      shadows = model.shadow_info['DisplayShadows']
      model.shadow_info['DisplayShadows'] = false
      path = ENV.fetch('SITEPLAN_PATCHES')
      File.write(File.join(DIR,'stage.log'),"spec")
      spec = JSON.parse(File.binread(File.join(path,'patches.json')))
      table = {}
      spec.each_with_index do |p,i|
        mat = model.materials.add("정사영상_#{i}")
        mat.texture = File.join(path,"#{i}.jpg")
        mat.set_attribute('siteplan','frame',[p['x'],p['y'],*p['span'],*p['size']])
        p['ids'].each { |id| table[data['triangles'][id].sort] = mat }
      end
    end
    used = {}
    error = 0.0
    if table && split
      faces.each do |face|
        id = face.get_attribute('siteplan','tin')
        mat = table.fetch(data['triangles'].fetch(id).sort)
        x,y,w,h = mat.get_attribute('siteplan','frame')
        pairs = face.vertices.flat_map do |vertex|
          p = vertex.position
          v = p.transform(transforms.fetch(face.entityID))
          [p,Geom::Point3d.new((v.x.to_m-x)/w,1+(v.y.to_m-y)/h,1)]
        end
        face.position_material(mat,pairs,true)
        used[mat] = true
      end
    elsif table
      File.write(File.join(DIR,'stage.log'),"triangles")
      triangles = faces.map do |face|
        pts = face.vertices.map(&:position)
        ids = pts.map { |v| index.fetch([v.x.to_m.round(5),v.y.to_m.round(5)]) }
        [pts, table.fetch(ids.sort)]
      end
      File.write(File.join(DIR,'stage.log'),"replace terrain")
      old = group
      group = model.entities.add_group
      group.name = old.name
      group.layer = old.layer
      group.transformation = old.transformation
      old.name = '01_원본지표_보관'
      old.layer = model.layers.add('원본지표_보관')
      old.layer.visible = false
      File.write(File.join(DIR,'stage.log'),"group.entities.build")
      triangles.group_by(&:last).each do |mat,items|
        part = group.entities.add_group
        part.name = mat.name
        x,y,w,h = mat.get_attribute('siteplan','frame')
        SitePlanFaces.build(part.entities) do |builder|
          items.each do |pts,_|
            face = builder.add_face(pts)
            face.reverse! if face.normal.z < 0
            pairs = pts.flat_map { |v| [v,Geom::Point3d.new((v.x.to_m-x)/w,1+(v.y.to_m-y)/h,1)] }
            face.position_material(mat,pairs,true)
            face.edges.each { |e| e.hidden = true }
          end
        end
        used[mat] = true
      end
    else
      File.write(File.join(DIR,'stage.log'),"faces.each")
      faces.each do |face|
        mat = face.material
        x,y,w,h,n,m = mat.get_attribute('siteplan','frame')
        unless used[mat]
          raise '재질 크기 오류' unless [mat.texture.image_width,mat.texture.image_height] == [n,m]
          raise '영상 복원 오류' if mat.texture.image_rep.data.empty?
          used[mat] = true
        end
        helper = face.get_UVHelper(true,false)
        face.vertices.each do |vertex|
          v = split ? vertex.position.transform(transforms.fetch(face.entityID)) : vertex.position
          a,b = (v.x.to_m-x)/w,1+(v.y.to_m-y)/h
          raise '타일 경계 오류' unless a.between?(0,1) && b.between?(0,1)
          q = helper.get_front_UVQ(vertex.position)
          error = [error,(q.x/q.z-a).abs*n,(q.y/q.z-b).abs*m].max
        end
      end
    end
    raise "UV #{error}px" if error > 0.5
    if table
      model.rendering_options['RenderMode'] = 2
      model.rendering_options['Texture'] = true
      File.write(File.join(DIR,'stage.log'),"model.commit_operation")
      model.commit_operation
      model.shadow_info['DisplayShadows'] = shadows
      File.write(File.join(DIR,'stage.log'),"SKP 저장")
      raise '저장 실패' unless model.save(File.join(DIR,'verify.skp'))
    else
      model.active_view.write_image(filename: File.join(DIR,'내장검사.png'),width: 1800,height: 1200,antialias: true)
    end
    File.write(File.join(DIR,stage+'.json'),JSON.generate(faces: faces.size,materials: used.size,max_error_px: error))
  end
  UI.start_timer(2,false) do
    model = Sketchup.active_model
    stage = File.basename(model.path,'.skp')
    next unless %w[source verify].include?(stage) && File.identical?(model.path,File.join(DIR,stage+'.skp'))
    begin
      run(model,stage)
    rescue Exception => e
      model.abort_operation if stage=='source'
      File.write(File.join(DIR,'error.txt'),[e.message,*e.backtrace].join("\n"))
    ensure
      UI.start_timer(1,false) { Sketchup.quit if Sketchup.active_model == model && !model.modified? }
    end
  end
end
