# encoding: UTF-8
require 'json'
module SitePlanDesignCopy
  extend self
  DIR=ENV.fetch('SITEPLAN_SITE_RUN')
  def keep?(obj)
    (obj.respond_to?(:name) && obj.name.to_s.start_with?('보호_')) ||
      obj.layer.name.start_with?('보호_') || obj.get_attribute('siteplan','protect').to_s=='1'
  end

  def extract(model)
    groups=[]
    top=[]
    model.entities.to_a.each do |obj|
      if keep?(obj)
        top << obj
      elsif obj.is_a?(Sketchup::Group) && obj.name=='05_주변건물'
        obj.entities.grep(Sketchup::Group).each do |child|
          groups << [child,obj.transformation] if keep?(child)
        end
      end
    end
    count=top.size+groups.size
    raise '보호_ 이름이나 태그를 지정한 최상위 객체 또는 주변 건물이 없습니다.' if count==0
    model.start_operation('설계 추출',true)
    parent=top.empty? ? model.entities.add_group : model.entities.add_group(top)
    groups.each do |g,t|
      child=parent.entities.add_instance(g.definition,parent.transformation.inverse*t*g.transformation)
      child.name=g.name
      child.material=g.material
      g.attribute_dictionaries&.each do |dict|
        next unless dict.name=='siteplan'
        dict.each_pair { |k,v| child.set_attribute('siteplan',k,v) }
      end
    end
    ids=parent.entities.map { |o| o.get_attribute('siteplan','id') }.compact
    tr=parent.transformation.to_a
    raise '보호 형상 저장 실패' unless parent.definition.save_as(File.join(DIR,'수동형상.skp'))
    model.abort_operation
    {'count'=>count,'ids'=>ids,'tr'=>tr}
  end

  def insert(model)
    info=JSON.parse(File.read(File.join(DIR,'추출.json'),encoding:'UTF-8'))
    model.start_operation('설계 반영',true)
    block=model.definitions.load(File.join(DIR,'수동형상.skp'))
    raise '보호 형상을 불러오지 못했습니다.' unless block
    fresh=model.entities.add_instance(block,Geom::Transformation.new(info.fetch('tr')))
    fresh.name='보호_설계'
    model.entities.grep(Sketchup::Group).each do |g|
      next unless g.name=='05_주변건물'
      g.entities.grep(Sketchup::Group).each do |item|
        item.hidden=true if info.fetch('ids').include?(item.get_attribute('siteplan','id'))
      end
    end
    model.commit_operation
    raise '보호본 저장 실패' unless model.save(File.join(DIR,'설계보호본.skp'))
    info
  end

  UI.start_timer(1,false) do
    model=Sketchup.active_model
    mode=ENV.fetch('SITEPLAN_DESIGN')
    next if model.path.empty? || !File.identical?(model.path,File.join(DIR,mode+'.skp'))
    begin
      origin=model.get_attribute('siteplan','origin5186')
      data=JSON.parse(File.read(File.join(DIR,'..','model.json'),encoding:'UTF-8'))
      raise '모델 원점이 일치하지 않습니다.' unless origin && origin==data['origin']
      report=mode=='기존' ? extract(model) : insert(model)
    rescue Exception => e
      model.abort_operation rescue nil
      report={'error'=>e.message}
    end
    File.write(File.join(DIR,mode=='기존' ? '추출.json' : '보호.json'),JSON.generate(report))
    UI.start_timer(1,false) { Sketchup.quit if Sketchup.active_model==model && !model.modified? }
  end
end
