# frozen_string_literal: true
# Closed meshes shared with the Rhino writer. Imported into independent editable groups.
require 'digest'
require_relative 'face_builder'
module SitePlanBodies
  extend self

  MAP_NAME = '필지도로_자체지도'
  PROJECTION_NAME = '지표_투영지도'

  # One texture shared by every projected top. Keep the original ground.png
  # available for reconstruction without reading or embedding it in solid mode.
  def ground_material(model,data,path)
    mode = data.fetch('scene_mode','legacy')
    raise '잘못된 지표 표현 방식' unless %w[legacy geometry projection].include?(mode)
    model.set_attribute('siteplan','sceneMode',mode) unless mode == 'legacy'
    return nil if mode == 'geometry'
    if mode == 'projection' && (expected = data.dig('scene','groundSHA256'))
      raise '지표 투영 원본이 변경되었습니다' unless Digest::SHA256.file(path).hexdigest == expected
      model.set_attribute('siteplan','groundSHA256',expected)
    end
    material = model.materials.add(mode == 'projection' ? PROJECTION_NAME : MAP_NAME)
    material.texture = path
    if mode == 'projection'
      image = material.texture
      model.set_attribute('siteplan','terrainTextureSize',[image.image_width,image.image_height])
    end
    material
  end

  def check_material(model,data)
    mode = data.fetch('scene_mode','legacy')
    stored = model.get_attribute('siteplan','sceneMode','legacy')
    raise '지표 표현 방식 불일치' unless mode == stored
    return [nil,0,0] if mode == 'geometry'
    material = model.materials[mode == 'projection' ? PROJECTION_NAME : MAP_NAME]
    image = material&.texture
    raise '지표 영상 누락' unless image
    w,h = image.image_width,image.image_height
    if mode == 'projection'
      raise '지표 투영 원본 식별값 불일치' unless model.get_attribute('siteplan','groundSHA256') == data.dig('scene','groundSHA256')
      size = data.dig('scene','textureSize')
      raise '지표 투영 해상도 불일치' if size && [w,h] != size
      unless w>0 && h>0 && [w,h] == model.get_attribute('siteplan','terrainTextureSize') &&
             !image.image_rep.data.empty?
        raise '내장 지표 영상 복원 오류'
      end
    end
    [material,w,h]
  end

  def check_solid_surface(root,part)
    unless root.visible? && root.layer.visible? && part.visible? &&
           part.material && !part.material.texture &&
           part.material.color.to_a.first(3) == part.get_attribute('siteplan','groundRGB')
      raise "지표 단색 재질·표시 오류 · #{root.name}"
    end
  end

  # Ground-level walks/markings can be rasterized. A remaining bridge or
  # underpass batch with the same role must still have physical faces.
  def check_projected_streets(counts,faces)
    %w[22 23].each do |code|
      solids = counts.any? { |tag,n| tag.start_with?("#{code}_") && n>0 }
      raise "투영 지표의 입체 시설 수 불일치 · #{code}" unless solids == (faces.fetch(code)>0)
    end
  end

  def generate(model, data, path, texture)
    roots = model.entities.grep(Sketchup::Group).to_h { |g| [g.name,g] }
    waters = data.fetch('hydro',{}).fetch('surfaces',[]).to_h { |row| [row['id'],row] }
    counts = Hash.new(0)
    colors = {}
    File.foreach(path,encoding:'UTF-8') do |line|
      b = JSON.parse(line)
      tag = b['layer']
      parent = roots[tag] ||= SitePlanDetail.layer(model,tag)
      if tag == '08_사업지형_추출용'
        parent.layer.visible = false
        parent.set_attribute('siteplan','area_m2',data['siteArea'])
      end
      counts[tag] += 1
      part = parent.entities.add_group
      part.name = b['name']
      if !texture && b['ids']
        rgb = b.fetch('color').scan(/../).map(&:hex)
        part.material = colors[[tag,rgb]] ||= begin
          mat = model.materials.add('지표_'+tag.delete_prefix('01_'))
          mat.color = Sketchup::Color.new(*rgb)
          mat
        end
        part.set_attribute('siteplan','groundRGB',rgb)
      else
        part.material = '#'+b['color']
      end
      part.set_attribute('siteplan','body',tag)
      part.set_attribute('siteplan','confidence',b.fetch('confidence'))
      part.set_attribute('siteplan','sectionM',b['depth'])
      part.set_attribute('siteplan','supportId',b['support']) if b['support']
      if tag == '28_수면'
        row = waters.fetch(b['support'])
        %w[heightEl heightBasis source].each { |k| part.set_attribute('siteplan',k,row[k]) if row[k] }
      end
      paint = tag == '23_노면표시'
      part.casts_shadows = false if paint || tag == '28_수면'
      build(part,b,texture,paint)
    end
    model.set_attribute('siteplan','splitGround',true)
    model.set_attribute('siteplan','bodyCounts',JSON.generate(counts))
  end

  def build(group,b,texture,paint)
    scale = b.fetch('scale',1)
    points = b['p'].map { |x,y,z| Geom::Point3d.new((x*scale).m,(y*scale).m,(z*scale).m) }
    if b['ids']
      group.set_attribute('siteplan','surfaceArea',b['area'])
      group.set_attribute('siteplan','topFaces',b['n'])
    end
    extra = 0
    SitePlanFaces.build(group.entities) do |builder|
      b['f'].each_with_index do |ids,i|
        pts = ids.map { |j| points[j] }
        begin
          face = builder.add_face(pts)
        rescue ArgumentError => e
          if pts.size==4
            builder.add_face(pts[0],pts[1],pts[2])
            builder.add_face(pts[0],pts[2],pts[3])
            extra += 1
            next
          end
          raise "#{e.message} · #{b['layer']} #{b['name']} #{scale} #{i} · #{ids.map { |j| b['p'][j] }}"
        end
        raise "입체 면 작성 오류 · #{b['name']} #{i}" unless face
        normal = (pts[1]-pts[0]).cross(pts[2]-pts[0])
        face.reverse! if face.normal.dot(normal)<0
        if b['ids'] && i<b['n']
          if texture
            pairs = ids.flat_map do |j|
              p = b['p'][j]
              [points[j],Geom::Point3d.new(p[3],1-p[4],1)]
            end
            face.position_material(texture,pairs,true)
          end
          face.set_attribute('siteplan','tin',b['ids'][i])
        end
        face.casts_shadows = false if paint
      end
    end
    k = 1.0/scale
    if b['frame']
      x,y,z,u,v,factor=b['frame']
      origin=Geom::Point3d.new(x.m,y.m,z.m)
      axes=Geom::Transformation.axes(origin,[u,v,0],[-v,u,0],[0,0,1])
      group.transformation = axes * Geom::Transformation.scaling(ORIGIN,k,k/factor,k)
      group.set_attribute('siteplan','worldPoints',JSON.generate(b['world']))
    elsif scale != 1
      group.transformation = Geom::Transformation.scaling(ORIGIN,k,k,k)
    end
    group.entities.grep(Sketchup::Edge).each do |edge|
      if paint
        edge.hidden = true
      elsif edge.faces.size==2 && edge.faces[0].normal.dot(edge.faces[1].normal)>0.92
        edge.soft = edge.smooth = true
      end
    end
    group.set_attribute('siteplan','bodyFaces',b['f'].length+extra)
    unless group.manifold?
      bad = group.entities.grep(Sketchup::Edge).reject { |e| e.faces.size==2 }
      fail "비폐합 입체 · #{b['layer']} #{b['name']} · 면 #{b['f'].length} · 배율 #{scale} · #{bad.size} #{bad.first(2).map { |e| [e.faces.size, e.start.position.to_a.map { |x| x.to_m/scale }] }}"
    end
  end

  def verify(model,data)
    counts, areas = Hash.new(0),Hash.new(0.0)
    error = 0.0
    tops = 0
    actual = Array.new(data['triangles'].size,0.0)
    texture,width,height = check_material(model,data)
    model.entities.grep(Sketchup::Group).each do |root|
      root.entities.grep(Sketchup::Group).each do |g|
        tag = g.get_attribute('siteplan','body')
        next unless tag
        counts[tag] += 1
        faces = g.entities.grep(Sketchup::Face)
        unless root.name==tag && root.layer.name==tag && g.manifold? && faces.size==g.get_attribute('siteplan','bodyFaces')
          raise "입체 재검사 오류 · #{tag} #{g.name}"
        end
        if (reference=g.get_attribute('siteplan','worldPoints'))
          vertices=faces.flat_map(&:vertices).uniq.map { |v| v.position.transform(g.transformation) }
          expected=JSON.parse(reference)
          unless vertices.size==expected.size && expected.all? { |x,y,z|
            p=Geom::Point3d.new(x.m,y.m,z.m)
            vertices.any? { |q| p.distance(q).to_m<0.0000001 }
          }
            raise '미세 도색 좌표 복원 오류'
          end
        end
        next unless g.get_attribute('siteplan','topFaces')
        check_solid_surface(root,g) unless texture
        tr = g.transformation
        area = 0.0
        n = 0
        faces.each do |face|
          id = face.get_attribute('siteplan','tin')
          next unless id
          raise '현황 윗면 재질·방향 오류' unless face.material==texture && face.normal.z>0
          n += 1
          projected = face.area(tr)*face.normal.z*0.0254**2
          actual[id] += projected
          area += projected
          a,b,c = data['triangles'][id].map { |k| data['nodes'][k] }
          dx,dy,ex,ey = b[0]-a[0],b[1]-a[1],c[0]-a[0],c[1]-a[1]
          det = dx*ey-ex*dy
          helper = face.get_UVHelper(true,false) if texture
          face.vertices.each do |vertex|
            p = vertex.position.transform(tr)
            x,y = p.x.to_m-a[0],p.y.to_m-a[1]
            u,v = (x*ey-y*ex)/det,(y*dx-x*dy)/det
            z = a[2]+(b[2]-a[2])*u+(c[2]-a[2])*v
            raise '분리된 지형 높이 오류' if (p.z.to_m-z).abs>0.0001
            next unless texture
            s,t = (3..4).map { |j| a[j]+(b[j]-a[j])*u+(c[j]-a[j])*v }
            q = helper.get_front_UVQ(vertex.position)
            raise '지표 투영 좌표 오류' if q.z.to_f.abs < 1e-12
            error = [error,(q.x/q.z-s).abs*width,(1-q.y/q.z-t).abs*height].max
          end
        end
        unless n==g.get_attribute('siteplan','topFaces') && (area-g.get_attribute('siteplan','surfaceArea')).abs<0.001
          raise '분리된 윗면 개수·면적 불일치'
        end
        tops += n
        areas[tag] += area
      end
    end
    raise '입체 개수 불일치' unless counts == JSON.parse(model.get_attribute('siteplan','bodyCounts'))
    diff = data['triangles'].each_with_index.sum do |ids,i|
      a,b,c = ids.map { |k| data['nodes'][k] }
      ((b[0]-a[0])*(c[1]-a[1])-(c[0]-a[0])*(b[1]-a[1])).abs.then { |area| (area/2.0-actual[i]).abs }
    end
    raise "도로·블록 지형 면적 오차 #{diff}" if diff>[0.01,areas.values.sum*1e-7].max
    civil = {counts:counts, topFaces:tops, areaM2:areas.transform_values { |v| v.round(4) }}
    if %w[geometry projection].include?(data['scene_mode'])
      civil[:terrainTexture] = {width:width, height:height, faces:texture ? tops : 0}
    end
    [civil,error,texture]
  end
end
