# frozen_string_literal: true

# EntitiesBuilder arrived in SketchUp 2022. These callers only need add_face.
# On 2021 use the native Entities method, with the same downstream solid checks.
module SitePlanFaces
  def self.build(entities, &block)
    return entities.build(&block) if entities.respond_to?(:build)

    block.call(entities)
  end
end
