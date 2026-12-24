# frozen_string_literal: true

require 'tmpdir'
require 'json'
require_relative '../jijeokdo/site3d/detail'
require_relative '../jijeokdo/site3d/streets'
require_relative '../jijeokdo/site3d/cost_render'
module Geom
  Point3d = Struct.new(:x,:y,:z) do
    def distance(other) = Math.sqrt((x-other.x)**2+(y-other.y)**2+(z-other.z)**2)
  end
end
class Numeric
  def m = self
  def to_m = self
end
module Sketchup
  Group = Struct.new(:name,:entities)
  ComponentInstance = Struct.new(:definition,:transformation) do
    def dict = @dict ||= {}
    def get_attribute(space,key) = dict[[space,key]]
    def set_attribute(space,key,val) = dict[[space,key]] = val
  end
end

sites = {'cityDetail'=>{'enabled'=>true}, 'buildings'=>[], 'detail'=>{'trees'=>[[25,12,1]]}}
test_item = {'key'=>'park_round_near','tier'=>'near','form'=>'round','provenance'=>'proposal','distanceM'=>20.0}
records = {'park_trees'=>[test_item], 'street_trees'=>[]}
record = {'version'=>1,'trees'=>records,'buildings'=>[],'counts'=>{'trees_near'=>1}}
fixture = Struct.new(:name).new('수관 · park_round_near')
position = Struct.new(:origin).new(Geom::Point3d.new(25,12,1))
instance = Sketchup::ComponentInstance.new(fixture,position)
model = Struct.new(:entities).new([Sketchup::Group.new('16_공원 수목 배치안',[instance])])
SitePlanCost.stamp(instance,0,false)
SitePlanForest.stamp(instance,test_item)
raise 'disabled LOD' if SitePlanForest.plan({})
Dir.mktmpdir do |dir|
  ENV['SITEPLAN_SITE_RUN'] = dir
  File.write(File.join(dir,'도시상세도.json'),JSON.generate(record),encoding:'UTF-8')
  raise 'missing metadata' unless SitePlanForest.verify(model,sites)==record['counts']
  [proc { position.origin.x=34 },proc { position.origin.x=25; SitePlanCost.stamp(instance,0,true) },
   proc { SitePlanCost.stamp(instance,0,false); instance.set_attribute(SitePlanForest::KEY,'tier','middle') }].each do |change|
    change.call
    rejected = begin
      SitePlanForest.verify(model,sites)
      false
    rescue RuntimeError => error
      error.message.include?('불일치')
    end
    raise 'bad placement accepted' unless rejected
  end
end
puts 'forest: placement, tier and protection passed'
