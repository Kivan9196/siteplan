# frozen_string_literal: true
require 'set'

# Output-only representation and measurements for the selected SketchUp detail level.
module SitePlanCost
  extend self
  FAMILIES = {'25' => 'lights', '26' => 'street_trees', '16' => 'park_trees'}.freeze

  def indices(plan, name)
    Array(plan.dig('repetitions',name)).to_set
  end

  def light(model, height)
    name = format('가로등 원경 %gm',height)
    model.definitions[name] || begin
      item = model.definitions.add(name)
      outline = [[-0.09,0.0],[0.09,0.0],[0.09,height-0.42],[1.95,height-0.42],
                 [1.95,height],[-0.09,height]]
      face = item.entities.add_face(outline.reverse.map { |x,z| [x.m,-0.09.m,z.m] })
      face.reverse! if face.normal.y < 0
      face.pushpull(0.18.m)
      item.entities.grep(Sketchup::Face).each do |side|
        side.material = side.bounds.min.x.to_m>1.90 ? '#E8E6DC' : '#5D6266'
      end
      item
    end
  end

  def tree(model, park: false, diameter: nil)
    name = park ? '공원 수목 원경' : '가로수 원경'
    name += " 수관 #{diameter}" if diameter
    model.definitions[name] || begin
      item = model.definitions.add(name)
      radius,rise,wide,top,bottom = park ? [0.16,2.2,2.3,7.0,1.7] : [0.12,2.6,1.7,6.9,2.5]
      radius *= 3.4 / diameter if diameter
      trunk = item.entities.add_group
      a,b,c,d = [[-radius,-radius,0],[radius,-radius,0],[0,radius,0],[0,0,rise]].map { |p| p.map(&:m) }
      [[c,b,a],[a,b,d],[b,c,d],[c,a,d]].each { |points| trunk.entities.add_face(points) }
      trunk.material = '#77644E'
      height = (park ? 4.0 : 4.3).m
      ring = [[wide.m,0,height],[0,wide.m,height],[-wide.m,0,height],[0,-wide.m,height]]
      ring.each_with_index do |point,i|
        other = ring[(i+1)%4]
        item.entities.add_face(point,other,[0,0,top.m])
        item.entities.add_face(other,point,[0,0,bottom.m])
      end
      item
    end
  end

  def stamp(instance, index, low)
    instance.set_attribute('siteplan','costIndex',index)
    instance.set_attribute('siteplan','costReduced',low)
  end

  def merge_map(plan)
    Array(plan['merges']).group_by { |row| row.fetch('path') }
  end

  def merged_batches(paths, key, original, walk, chunk)
    operations = paths[key]
    return nil unless operations
    indices = original.each_index.to_a
    groups = walk ? indices.partition { |i| original[i].length==3 } : [indices]
    batches = groups.flat_map { |items| items.each_slice(chunk).to_a }
    membership = {}
    batches.each_with_index { |items,batch| items.each { |i| membership[i] = batch } }
    starts = {}
    skipped = Set.new
    operations.each do |row|
      ids = row.fetch('indices').sort
      expected_size = row['surfaceKind']=='curb' ? 4 : 3
      raise '중복 또는 범위 밖 경량화 면' unless ids.length == 2 && ids.uniq.length == 2 &&
        ids.all? { |i| i.is_a?(Integer) && i >= 0 && i < original.length && !skipped.include?(i) } &&
        membership[ids.first]==membership[ids.last] && ids.all? { |i| original[i].length==expected_size }
      replacements = row.fetch('polygons')
      raise '잘못된 경량화 네모 면' unless replacements.length==1 && replacements.first.length==4
      starts[ids.first] = replacements.first
      skipped.merge(ids)
    end
    batches.map { |items| items.filter_map { |i| starts[i] || (original[i] unless skipped.include?(i)) } }
  end

  def geometry_count(entities, cache)
    totals = [0,0]
    entities.each do |item|
      if item.is_a?(Sketchup::Face)
        totals[0] += 1
      elsif item.is_a?(Sketchup::Edge)
        totals[1] += 1
      elsif item.is_a?(Sketchup::Group) || item.is_a?(Sketchup::ComponentInstance)
        definition = item.definition
        a,b = cache[definition] ||= geometry_count(definition.entities,cache)
        totals[0] += a
        totals[1] += b
      end
    end
    totals
  end

  def surface_measurement(part, totals)
    faces = part.entities.grep(Sketchup::Face)
    totals[0] += faces.length
    faces.each do |face|
      area = face.area(part.transformation) * 0.0254**2
      totals[1] += area
      face.normal.to_a.each_with_index { |normal,i| totals[2+i] += area*normal.abs }
    end
    part.entities.grep(Sketchup::Edge).each do |edge|
      next unless edge.faces.size==1
      a,b = [edge.start,edge.end].map { |vertex| vertex.position.to_a.map(&:to_m) }
      length = edge.length.to_m
      totals[5] += length
      a.zip(b).each_with_index do |(p,q),i|
        totals[6+i] += length*(p+q)/2.0
        totals[9+i] += length*(p*p+p*q+q*q)/3.0
      end
    end
  end

  def count(model)
    cache = {}
    expanded_faces,expanded_edges = geometry_count(model.entities,cache)
    definitions = cache.keys.sum { |item| item.entities.grep(Sketchup::Face).size }
    definition_edges = cache.keys.sum { |item| item.entities.grep(Sketchup::Edge).size }
    families = FAMILIES.to_h do |prefix,name|
      group = model.entities.grep(Sketchup::Group).find { |item| item.name.start_with?(prefix+'_') }
      instances = group ? group.entities.grep(Sketchup::ComponentInstance) : []
      rows = instances.map do |instance|
        index = instance.get_attribute('siteplan','costIndex')
        low = instance.get_attribute('siteplan','costReduced') == true
        bbox = instance.definition.bounds
        size = [bbox.min,bbox.max].flat_map { |point| point.to_a.map { |n| n.to_m.round(4) } }
        transform = instance.transformation.to_a.map { |n| n.round(9) }
        definition_faces = (cache[instance.definition] ||= geometry_count(instance.definition.entities,cache))[0]
        [index,low,transform,instance.get_attribute('siteplan','supportId'),instance.material&.color&.to_a,size,definition_faces]
      end.sort_by(&:first)
      [name,{count: rows.length,rows: rows}]
    end
    roots = model.entities.grep(Sketchup::Group)
    protected = roots.filter_map do |group|
      prefix = group.name[0,2]
      next if FAMILIES.key?(prefix)
      box = group.bounds
      bounds = box.valid? ? [box.min,box.max].map { |point| point.to_a.map { |n| n.to_m.round(5) } } : nil
      counts = %w[22 23].include?(prefix) ? nil : geometry_count(group.entities,cache)
      [group.name,group.layer.name,group.hidden?,bounds,counts]
    end.sort_by(&:first)
    surfaces = Hash.new { |map,key| map[key] = [0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0,0.0] }
    roots.select { |group| %w[22 23].include?(group.name[0,2]) }.each do |group|
      group.entities.grep(Sketchup::Group).each do |part|
        key = [group.name,part.name,part.get_attribute('siteplan','supportId','').to_s,part.material&.color&.to_a]
        surface_measurement(part,surfaces[key])
      end
    end
    {definitionFaces: definitions+model.entities.grep(Sketchup::Face).size,
     definitionEdges: definition_edges+model.entities.grep(Sketchup::Edge).size,
     expandedFaces: expanded_faces,expandedEdges: expanded_edges,placed: families,protected: protected,
     surfaces: surfaces.sort_by { |key,_| key.to_json }.map { |key,numbers| [key,[numbers[0],*numbers.drop(1).map { |n| n.round(6) }]] }}
  end
end
