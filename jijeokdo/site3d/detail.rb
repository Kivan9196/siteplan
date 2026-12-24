# frozen_string_literal: true
require_relative 'forest'
module SitePlanDetail
  extend self
  def layer(model,name,visible=true)
    g = model.entities.add_group
    g.name = name
    g.layer = model.layers.add(name)
    g.layer.visible = visible
    g
  end

  def pt(p,lift=0)
    Geom::Point3d.new(p[0].m,p[1].m,(p[2]+lift).m)
  end

  # Each part checks the site elements the user kept (elements.py); none listed means all.
  def generate(model,data,plan={})
    lod = SitePlanForest.plan(data)
    SitePlanForest.buildings(model,data,lod)
    d = data['detail']
    return unless d
    on = data['elements']
    want = ->(key) { on.nil? || on.include?(key) }
    review = want.('review')
    (review ? d['lines'] : {}).each do |name,rings|
      item = layer(model,"13_#{name}경계",false)
      rings.each { |line| item.entities.add_edges(line.map { |p| pt(p,0.1) }) }
    end
    markings = layer(model,'15_노면선 검토',false) if review && !d.fetch('markings',[]).empty?
    (review ? d.fetch('markings',[]) : []).group_by(&:first).each do |code,rows|
      item = markings.entities.add_group
      item.name = "B2_#{code}"
      rows.each { |_,line| item.entities.add_edges(line.map { |p| pt(p,0.12) }) }
    end
    plant = want.('park_trees') ? d['trees'] : []
    return finish(model,data,want) if plant.empty?
    trees = layer(model,'16_공원 수목 배치안')
    distant = SitePlanCost.indices(plan,'park_trees')
    plant.each_with_index do |p,i|
      tr = Geom::Transformation.translation(pt(p).to_a)*Geom::Transformation.scaling(ORIGIN,0.8+0.06*(i%6))
      low = distant.include?(i)
      item = lod && lod['trees']['park_trees'].fetch(i)
      shape = if low
                SitePlanCost.tree(model,park:true)
              elsif item
                SitePlanForest.definition(model,lod,item)
              else
                tree_definition(model)
              end
      o = trees.entities.add_instance(shape,tr)
      o.material = item ? '#'+item['color'] : %w[#62835D #74966A #53775D][i%3]
      SitePlanForest.stamp(o,item) if item
      o.set_attribute('siteplan','confidence','estimate')
      o.set_attribute('siteplan','supportId','ground') if data['supports']
      SitePlanCost.stamp(o,i,low)
    end
    finish(model,data,want)
  end

  def tree_definition(model)
    name = '수목 검토용'
    found = model.definitions[name]
    return found if found
    tree = model.definitions.add(name)
    ents = tree.entities
    trunk = ents.add_face(ents.add_circle(ORIGIN,Z_AXIS,0.16.m,6))
    trunk.reverse! if trunk.normal.z < 0
    trunk.pushpull(2.2.m)
    ents.grep(Sketchup::Face).each { |f| f.material = '#77644E' }
    ring = 8.times.map { |i| [Math.cos(i*Math::PI/4)*2.3.m, Math.sin(i*Math::PI/4)*2.3.m,4.m] }
    ring.each_with_index do |p,i|
      q = ring[(i+1)%8]
      ents.add_face(p,q,[0,0,7.m])
      ents.add_face(q,p,[0,0,1.7.m])
    end
    tree
  end

  # Subway exits, storey lines and building skirts.
  def finish(model,data,want)
    d = data['detail']
    review = want.('review')
    if review
      exits = layer(model,'17_지하철 출입구 위치',false)
      d.fetch('exits',[]).each do |title,p|
        exits.entities.add_cpoint(pt(p))
        exits.entities.add_text(title,pt(p),[0,0,4.m])
      end
      return if data.dig('cityDetail','enabled')
      base = layer(model,'18_저층부 구분선 추정',false)
    end
    return unless review
    data['buildings'].each do |row|
      next if row['target']
      loop = row['loops'].first
      if review && row['floors']>=4 && Math.hypot(*loop.first)<350
        h = row['base'] + row['height'] * 2.0 / row['floors']
        base.entities.add_edges((loop+[loop.first]).map { |x,y| pt([x,y,h]) })
      end
    end
  end
end
