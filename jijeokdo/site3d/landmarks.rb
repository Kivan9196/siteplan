# frozen_string_literal: true
require_relative 'glb_buildings'

module SitePlanLandmarks
  extend self
  TAGS = {'building'=>'41_랜드마크','roof'=>'42_옥상 상세','infrastructure'=>'43_토목 특수형상'}.freeze
  ORIGINAL = '44_랜드마크 원본'
  DICT = 'siteplan.special'

  def generate(model, data, originals)
    return unless data['landmarks'] && !data['landmarks'].empty?
    palette = {}
    objects = originals.group_by { |g| g.get_attribute('siteplan','id') }
    data['landmarks'].each do |item|
      tag = TAGS.fetch(item['kind'])
      group = model.entities.add_group
      group.name = tag + ' · ' + item.fetch('name')
      group.layer = model.layers.add(tag)
      group.set_attribute(DICT,'hash',item.fetch('sha256'))
      group.set_attribute(DICT,'source',item.fetch('source'))
      group.set_attribute(DICT,'ids',item.fetch('buildingIds').join(','))
      group.set_attribute('siteplan','confidence','derived')
      SitePlanGlbBuildings.populate(group,item,model,palette)
      next unless item['kind']=='building'
      item['buildingIds'].each do |fid|
        rows = objects.fetch(fid)
        raise '랜드마크 원본 ID 충돌' unless rows.size==1 && !rows.first.get_attribute('siteplan','target')
        rows.first.layer=model.layers.add(ORIGINAL)
        rows.first.layer.visible=false
      end
    end
  end

  def verify(model,data,originals)
    items = data.fetch('landmarks',[])
    return if items.empty?
    details = model.entities.grep(Sketchup::Group).select { |g| TAGS.value?(g.layer.name) }
    expected = items.select { |i| i['kind']=='building' }.flat_map { |i| i['buildingIds'] }.sort
    hidden = originals.select { |g| g.layer.name==ORIGINAL }
    raise '랜드마크 원본 보존 실패' unless hidden.map { |g| g.get_attribute('siteplan','id') }.sort==expected &&
      hidden.all? { |g| !g.layer.visible? && g.manifold? } && details.length==items.size
    result = items.map do |item|
      group = details.find { |g| g.get_attribute(DICT,'hash')==item['sha256'] }
      raise '특수 형상 또는 출처 누락' unless group && group.layer.visible? && !group.hidden? &&
        group.layer.name==TAGS.fetch(item['kind']) && group.get_attribute(DICT,'source')==item['source'] &&
        group.get_attribute(DICT,'ids')==item['buildingIds'].join(',')
      faces = group.entities.grep(Sketchup::Face)
      bounds = SitePlanGlbBuildings.bounds(group)
      raise '특수 형상 면 또는 위치 불일치' unless faces.size==item['triangles'] &&
        bounds.zip(item['bounds']).all? { |u,v| (u-v).abs < 0.001 }
      [item['sha256'],faces.size,SitePlanGlbBuildings.geometry_digest(faces)]
    end
    {applied: result.size, faces: result.sum { |row| row[1] }, rows: result, originals: expected}
  end
end
