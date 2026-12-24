# frozen_string_literal: true

require 'json'

# Shared definitions are specified once by forest.py, in local metres.
# Keep every survey solid editable, including its original holes and height.
module SitePlanForest
  extend self
  TAG = '18_건물 외곽선 (기준 형상)'
  KEY = 'siteplan.forest'
  FAMILIES = {'street_trees'=>'26_', 'park_trees'=>'16_'}.freeze

  def plan(data)
    return unless data.dig('cityDetail','enabled') == true
    path = File.join(ENV.fetch('SITEPLAN_SITE_RUN'),'도시상세도.json')
    value = JSON.parse(File.read(path,encoding:'UTF-8'))
    raise '도시 상세도 버전 또는 건물 수 불일치' unless value['version']==1 && value.fetch('buildings').length==data.fetch('buildings').length
    value
  end

  def definition(model, lod, item)
    name = '수관 · ' + item.fetch('key')
    found = model.definitions[name]
    return found if found
    spec = lod.fetch('definitions').fetch(item['key'])
    tree = model.definitions.add(name)
    trunk = tree.entities.add_group
    r, height, sides = spec.fetch('trunk')
    base = trunk.entities.add_face(trunk.entities.add_circle(ORIGIN,Z_AXIS,r.m,sides))
    base.reverse! if base.normal.z < 0
    base.pushpull(height.m)
    trunk.material = '#705946'
    crown = tree.entities.add_group
    nodes = spec.fetch('nodes').map { |p| Geom::Point3d.new(*p.map(&:m)) }
    mesh = Geom::PolygonMesh.new(nodes.size,spec['faces'].length)
    ids = nodes.map { |p| mesh.add_point(p) }
    spec['faces'].each { |tri| mesh.add_polygon(tri.map { |i| ids.fetch(i) }) }
    crown.entities.add_faces_from_mesh(mesh,0)
    crown.entities.grep(Sketchup::Edge).each { |edge| edge.soft=true; edge.smooth=true }
    raise '수관 입체 형상 오류' unless crown.manifold? && trunk.manifold?
    tree
  end

  def stamp(instance, item)
    %w[key tier form provenance distanceM].each do |key|
      instance.set_attribute(KEY,key,item[key]) unless item[key].nil?
    end
    instance.set_attribute(KEY,'formSource','illustrative')
  end

  # Curves coincide with the original perimeter. Do not model a parapet or
  # assign a storey height in the absence of supporting data.
  def buildings(model,data,lod)
    return unless lod
    main = model.entities.grep(Sketchup::Group).find { |g| g.name=='05_주변건물' }
    return unless main
    originals = main.entities.grep(Sketchup::Group).group_by { |g| [g.get_attribute('siteplan','id'),g.name] }
    root = nil
    lod.fetch('buildings').each_with_index do |spec,i|
      next unless spec
      row = data['buildings'].fetch(i)
      group = originals.fetch([row.fetch('id'),row.fetch('name')]).shift
      group.set_attribute(KEY,'tier',spec['tier'])
      group.set_attribute(KEY,'distanceM',spec['distanceM'])
      group.material = '#'+spec['wall']
      group.entities.grep(Sketchup::Face).each { |face| face.material='#'+spec['roof'] if face.normal.z > 0.99 }
      next if spec['levels'].empty?
      root ||= SitePlanDetail.layer(model,TAG,false)
      outline = root.entities.add_group
      outline.name = row['name']
      outline.set_attribute(KEY,'index',i)
      spec['levels'].each do |level|
        z = row['base'] + (level=='top' ? row['height'] : 0)
        spec['rings'].each do |idx|
          points = row['loops'].fetch(idx).map { |x,y| Geom::Point3d.new(x.m,y.m,z.m) }
          points << points.first if points.first != points.last
          outline.entities.add_edges(points)
        end
      end
    end
  end

  def verify(model, data)
    lod = plan(data)
    groups = model.entities.grep(Sketchup::Group)
    FAMILIES.each do |family,prefix|
      group = groups.find { |g| g.name.start_with?(prefix) }
      instances = group ? group.entities.grep(Sketchup::ComponentInstance) : []
      expected = lod['trees'].fetch(family)
      raise '수목 배치 수 불일치' unless expected.length==instances.length
      source = family == 'park_trees' ? data.dig('detail','trees') : data.dig('streets','furniture','trees')
      instances.sort_by { |obj| obj.get_attribute('siteplan','costIndex') }.each_with_index do |obj,index|
        item = expected.fetch(index)
        xyz = obj.transformation.origin
        delta = xyz.distance(Geom::Point3d.new(*source[index].first(3).map(&:m)))
        low = obj.get_attribute('siteplan','costReduced')
        correct = low ? item['tier']=='far' : obj.definition.name=='수관 · '+item['key']
        fields = %w[key tier form provenance distanceM]
        unless correct && delta.to_m<0.0001 && obj.get_attribute('siteplan','costIndex')==index &&
               fields.all? { |k| obj.get_attribute(KEY,k)==item[k] }
          raise "수목 수형·거리·배치 불일치 (#{family} #{index})"
        end
      end
    end
    lines = groups.find { |g| g.name==TAG }
    by_index = lines ? lines.entities.grep(Sketchup::Group).to_h { |g| [g.get_attribute(KEY,'index'),g] } : {}
    lod.fetch('buildings').each_with_index do |spec,i|
      next unless spec && !spec['levels'].empty?
      row = data['buildings'].fetch(i)
      outline = by_index.delete(i)
      raise '건물 외곽선 누락' unless outline
      edges = outline.entities.grep(Sketchup::Edge)
      expected = spec['rings'].sum do |ring|
        v = row['loops'][ring]
        v.each_with_index.sum { |p,k| Math.hypot(p[0]-v[k-1][0],p[1]-v[k-1][1]) }
      end * spec['levels'].size
      actual = edges.sum { |edge| edge.length.to_m }
      raise '건물 외곽선 길이 불일치' if (actual-expected).abs > 0.001
    end
    raise '불필요한 건물 외곽선 생성' unless by_index.empty?
    lod.fetch('counts')
  end
end
